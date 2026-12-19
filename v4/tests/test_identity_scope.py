import importlib.util
import os
from pathlib import Path
import tempfile
from time import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("authlib") and importlib.util.find_spec("pycrdt"),"requires identity and collaboration")
class IdentityTests(unittest.TestCase):
    def test_signed_claims_and_membership(self):
        from joserfc import jwt
        from joserfc.jwk import RSAKey
        from highhxapp import room_oidc
        from highhxapp.collaboration_store import CollaborationStore
        key=RSAKey.generate_key(2048)
        public=key.as_dict(private=False)
        public["kid"]="integration"
        issuer="https://id.example.test"
        now=int(time())
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,HIGHHX_OIDC_ISSUER=issuer,
                HIGHHX_OIDC_CLIENT_ID="app",HIGHHX_OIDC_CLIENT_SECRET="test"):
            def verify(**extra):
                payload=dict(iss=issuer,aud="app",sub="stable",nonce="check",iat=now,exp=now+60)
                raw=jwt.encode({"alg":"RS256","kid":"integration"},{**payload,**extra},key)
                return room_oidc.verify(dict(id_token=raw,access_token="local"),{"keys":[public]},"check","app")
            subject=verify()
            self.assertEqual(subject,"stable")
            from joserfc.errors import JoseError
            for override in [dict(iss="https://wrong.test"),dict(aud="wrong"),dict(nonce="wrong"),dict(exp=now-600)]:
                with self.assertRaises((ValueError,JoseError)):
                    verify(**override)
            store=CollaborationStore(Path(folder))
            room=store.action(dict(action="create",title="team"),True)["id"]
            other=store.action(dict(action="create",title="other"),True)["id"]
            user=store.action(dict(action="provision_oidc",room=room,name="Member",subject=subject,role="editor"),True)["id"]
            with store.db.transaction() as db:
                session=room_oidc.complete(db,subject)
            self.assertEqual(store.action(dict(action="state",room=room),token=session["token"])["user"],user)
            with self.assertRaises(ValueError):
                store.action(dict(action="state",room=other),token=session["token"])
            store.action(dict(action="end_sessions",room=room,id=user),True)
            with store.db.transaction() as db,self.assertRaises(ValueError):
                room_oidc.complete(db,subject)

    def test_scim_boundaries(self):
        from highhxapp import scim,room_oidc
        from highhxapp.collaboration_store import CollaborationStore
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,HIGHHX_OIDC_ISSUER="https://id.example.test",
                HIGHHX_OIDC_CLIENT_ID="app",HIGHHX_OIDC_CLIENT_SECRET="test",HIGHHX_SCIM_TOKEN="k"*32):
            store=CollaborationStore(Path(folder))
            room=store.action(dict(action="create",title="Target"),True)["id"]
            other=store.action(dict(action="create",title="Other"),True)["id"]
            os.environ["HIGHHX_SCIM_ROOM"]=room
            with self.assertRaises(scim.RequestError):
                scim.authorize({"Authorization":"Bearer wrong"})
            self.assertEqual(scim.authorize({"Authorization":"Bearer "+"k"*32}),room)
            path="/scim/v2/Users"
            body=dict(userName="person",externalId="provider-12",displayName="Name",role="admin")
            code,entry=scim.dispatch(store,room,"POST",path,body)
            self.assertEqual(code,201)
            user=path+"/"+entry["id"]
            self.assertEqual(scim.dispatch(store,room,"GET",path+"?filter=userName%20eq%20%22person%22",None)[1]["totalResults"],1)
            with self.assertRaises(scim.RequestError):
                scim.dispatch(store,other,"GET",user,None)
            with store.db.transaction() as db:
                session=room_oidc.complete(db,body["externalId"])
            self.assertEqual(session["role"],"viewer")
            scim.dispatch(store,room,"PATCH",user,dict(Operations=[dict(op="Replace",path="active",value=False)]))
            with self.assertRaises(ValueError):
                store.action(dict(action="state",room=room),token=session["token"])
            with store.db.transaction() as db,self.assertRaises(ValueError):
                room_oidc.complete(db,body["externalId"])
            scim.dispatch(store,room,"PUT",user,body)
            self.assertEqual(scim.dispatch(store,room,"DELETE",user,None)[0],204)
