import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import whoisip


class DatabaseOptionsTests(unittest.TestCase):
    def test_findipadlist_uses_cidr_column_named_by_header(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "name,interface,ip_address\n"
                "lab,if1,10.2.0.0/16\n"
                "other,if2,192.168.0.0/16\n",
                encoding="utf-8",
            )

            result = whoisip.findipadlist(
                "10.2.3.4",
                database,
                ip_column_header="IP_ADDRESS",
            )

        self.assertEqual(result, ["lab,if1,10.2.0.0/16"])

    def test_findipadlist_reports_missing_header(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text("name,range\nlab,10.0.0.0/8\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "ip_address.*not found"):
                whoisip.findipadlist(
                    "10.2.3.4",
                    database,
                    ip_column_header="ip_address",
                )

    def test_database_path_template_substitutes_current_username(self):
        with patch("whoisip.getuser", return_value="Ada Lovelace"):
            database_path = whoisip.resolve_db_filepath(
                dbfilepath_template=r"C:\Users\{username}\data\intdb"
            )

        self.assertEqual(
            str(database_path),
            r"C:\Users\Ada Lovelace\data\intdb",
        )

    def test_parser_accepts_database_path_and_header(self):
        args = whoisip.build_parser().parse_args([
            "--dbfilepath",
            "networks.csv",
            "--ip-column-header",
            "ip_address",
            "--annotation-header",
            "site",
            "-m",
        ])

        self.assertEqual(args.dbfilepath, Path("networks.csv"))
        self.assertEqual(args.ip_column_header, "ip_address")
        self.assertEqual(args.annotation_header, "site")

    def test_parser_accepts_username_path_template(self):
        template = r"C:\Users\{username}\data\intdb"
        args = whoisip.build_parser().parse_args([
            "--dbfilepath-template",
            template,
        ])

        self.assertEqual(args.dbfilepath_template, template)


if __name__ == "__main__":
    unittest.main()
