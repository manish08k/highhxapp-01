import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "requires vault extra")
class VaultBoundary(unittest.TestCase):
    def test_authentication(self):
        from highhxapp.secure_vault import InvalidTag, seal, unlock
        data={"items":{"secret":"private-text-sentinel"}}
        blob=seal(data,"temporary test password")
        self.assertNotIn(b"private-text-sentinel",blob)
        self.assertEqual(unlock(blob,"temporary test password"),data)
        with self.assertRaises(InvalidTag):
            unlock(blob,"wrong password")
        with self.assertRaises(InvalidTag):
            unlock(blob[:-1]+bytes([blob[-1]^1]),"temporary test password")

    def test_totp(self):
        from highhxapp.secure_vault import otp
        self.assertEqual(otp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",59),"287082")

    def test_passphrase(self):
        from highhxapp.secure_vault import passphrase
        import itertools, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            words=Path(folder)/"words"
            words.write_text("word\n"*5000)
            with self.assertRaises(SystemExit):
                passphrase(words)
            dictionary={"".join(chars) for chars in itertools.product("abcdefghijklmnop",repeat=3)}
            words.write_text("\n".join(dictionary))
            phrase=passphrase(words).split("-")
            self.assertEqual(len(phrase),9)
            self.assertTrue(set(phrase)<=dictionary)
