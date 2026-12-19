"""Isolated WebAuthn client for the pinned team Vault origin. No software fallback."""
import re
from urllib.parse import urlsplit

from .vault_remote import request


def parse_options(remote, options, enroll):
    from fido2.webauthn import PublicKeyCredentialCreationOptions, PublicKeyCredentialRequestOptions
    address = urlsplit(remote["origin"])
    if (address.scheme != "https" or not address.hostname or address.username is not None
            or address.query or address.fragment or address.path not in ("", "/")):
        raise ValueError()
    if enroll:
        parsed = PublicKeyCredentialCreationOptions.from_dict(options)
        if (parsed.rp.id != address.hostname or parsed.user.id != remote["user"].encode()
                or parsed.authenticator_selection.user_verification != "required"
                or parsed.authenticator_selection.resident_key != "required"):
            raise ValueError()
    else:
        parsed = PublicKeyCredentialRequestOptions.from_dict(options)
        if parsed.rp_id != address.hostname or parsed.user_verification != "required":
            raise ValueError()
    if parsed.extensions or len(parsed.challenge) < 16:
        raise ValueError()
    return parsed


def authenticate(remote, enroll, prompt):
    from fido2.client import Fido2Client, DefaultClientDataCollector, UserInteraction
    from fido2.hid import CtapHidDevice

    class Interaction(UserInteraction):
        def prompt_up(self):
            print("Touch the connected security key.")

        def request_pin(self, permissions, rp_id):
            return prompt("Security key PIN")

        def request_uv(self, permissions, rp_id):
            print("Verify on your security key.")
            return True

    if not re.fullmatch("[a-f0-9]{32}",remote.get("user","")):
        raise ValueError()
    origin = remote["origin"]
    if not origin.isascii() or not origin.isprintable():
        raise ValueError()
    print(("Enroll" if enroll else "Authenticate"),"at",origin,"for membership",remote["user"])
    if prompt("Check the address independently and type the full HTTPS origin") != origin:
        raise ValueError()
    devices = list(CtapHidDevice.list_devices())
    try:
        if len(devices) != 1:
            raise SystemExit("Connect exactly one compatible FIDO2 security key.")
        client = Fido2Client(devices[0],DefaultClientDataCollector(origin),user_interaction=Interaction())
        prefix = "register" if enroll else "passkey"
        token = remote["token"] if enroll else None
        first = request(origin,dict(action=prefix+"_begin",room=remote["room"]),token)
        options = parse_options(remote,first["options"],enroll)
        if enroll:
            response = client.make_credential(options)
        else:
            result = client.get_assertion(options)
            selected = [n for n,entry in enumerate(result.get_assertions())
                        if entry.user and entry.user.get("id")==remote["user"].encode()]
            if len(selected)!=1:
                raise ValueError()
            response = result.get_response(selected[0])
        final = request(origin,dict(action=prefix+"_finish",room=remote["room"],
                                    handle=first["handle"],credential=dict(response)),token)
        if enroll:
            if final.get("ok") is not True:
                raise ValueError()
            return
        if (final.get("user")!=remote["user"] or final.get("authMethod")!="Passkey"
                or final.get("room")!=remote["room"] or not re.fullmatch("[A-Za-z0-9_-]{43}",final["token"])):
            raise ValueError()
        remote["token"]=final["token"]
    finally:
        for device in devices:
            device.close()
