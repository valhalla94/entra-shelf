import unittest
import tempfile
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from entra_shelf.registry import Registry
from entra_shelf.terraform import TerraformManager

class TestEntraShelf(unittest.TestCase):
    def test_sqlite_registry(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            db_path = tmp.name
        try:
            reg = Registry(db_path=db_path)
            user_id = reg.add_user("user1@example.com", "User One", "devs")
            self.assertIsNotNone(user_id)
            user = reg.get_user("user1@example.com")
            self.assertEqual(user["username"], "user1@example.com")
        finally:
            if os.path.exists(db_path):
                os.remove(db_path)

if __name__ == '__main__':
    unittest.main()
