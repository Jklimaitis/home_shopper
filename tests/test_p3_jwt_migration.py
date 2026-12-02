"""P3: troca do codec sem invalidar tokens HS256 já emitidos."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from test_api_security import load_auth, USER_ID


class JwtMigrationTests(unittest.TestCase):
    def test_runtime_codec_is_pyjwt(self):
        auth = load_auth()
        self.assertEqual(auth.jwt.__name__, "jwt")

    def test_required_claims_use_pyjwt_contract(self):
        auth = load_auth()
        with patch.object(auth.jwt, "decode", return_value={"sub": USER_ID, "type": "access"}) as decode:
            self.assertEqual(auth.verify_access_token("synthetic-token"), USER_ID)
        options = decode.call_args.kwargs["options"]
        self.assertEqual(options.get("require"), ["exp", "sub"])
        self.assertEqual(decode.call_args.kwargs["algorithms"], ["HS256"])

    def test_pre_migration_python_jose_token_is_still_accepted(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/legacy_hs256_jose.json").read_text())
        self.assertTrue(fixture["synthetic"])
        self.assertEqual(fixture["producer"], "python-jose 3.5.0")
        auth = load_auth({"JWT_SECRET_KEY": fixture["key"]})
        self.assertEqual(auth.verify_access_token(fixture["token"]), fixture["payload"]["sub"])
