"""Opt-in Touch ID unlock for a separately signed macOS Vault application."""
import sys

SERVICE = "app.highhx.vault.touchid.v1"


def security():
    if sys.platform != "darwin":
        raise ValueError()
    import Security as sec
    task = sec.SecTaskCreateFromSelf(None)
    identity, _ = sec.SecTaskCopyValueForEntitlement(task, "com.apple.application-identifier", None)
    if not identity or not str(identity).endswith(".app.highhx.vault"):
        raise ValueError("Use a separately signed HIGHHX Vault app.")
    return sec


def available():
    try:
        security()
        return True
    except Exception:
        return False


def query(sec, name):
    return {sec.kSecClass:sec.kSecClassGenericPassword, sec.kSecAttrService:SERVICE,
            sec.kSecAttrAccount:name, sec.kSecUseDataProtectionKeychain:True,
            sec.kSecAttrSynchronizable:False}


def disable(name):
    sec = security()
    result = sec.SecItemDelete(query(sec,name))
    if result not in (sec.errSecSuccess,sec.errSecItemNotFound):
        raise ValueError()


def enable(session, current):
    from Foundation import NSData
    from .secure_vault import unlock
    unlock(session.blob,current)
    sec = security()
    policy, _ = sec.SecAccessControlCreateWithFlags(
        None,sec.kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly,
        sec.kSecAccessControlBiometryCurrentSet,None)
    if policy is None:
        raise ValueError()
    name = session.path.stem
    item = query(sec,name)
    encoded = current.encode()
    item[sec.kSecValueData] = NSData.dataWithBytes_length_(encoded,len(encoded))
    item[sec.kSecAttrAccessControl] = policy
    item[sec.kSecAttrLabel] = "HIGHHX Vault · "+name
    disable(name)
    result, _ = sec.SecItemAdd(item,None)
    if result != sec.errSecSuccess:
        raise ValueError()
    session.audit("biometry-enabled","")


def open_session(path):
    from LocalAuthentication import LAContext
    from .vault_session import Session
    sec = security()
    item = query(sec,path.stem)
    context = LAContext.alloc().init()
    context.setLocalizedReason_("Unlock HIGHHX Vault · "+path.stem)
    context.setTouchIDAuthenticationAllowableReuseDuration_(0)
    item[sec.kSecUseAuthenticationContext] = context
    item[sec.kSecReturnData] = True
    try:
        status, result = sec.SecItemCopyMatching(item,None)
        if status != sec.errSecSuccess:
            raise ValueError()
        session = Session(path,bytes(result).decode())
        session.audit("biometric-unlock","")
        return session
    finally:
        context.invalidate()
