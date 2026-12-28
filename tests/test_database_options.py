import tempfile
import unittest
from pathlib import Path

import whoisip


class DatabaseOptionsTests(unittest.TestCase):
    def test_loads_cidr_column_named_by_header(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "name,interface,ip_address\n"
                "lab,if1,10.2.0.0/16\n"
                "other,if2,192.168.0.0/16\n",
                encoding="utf-8",
            )

            records, warnings = whoisip.load_interface_database(
                database,
                ip_column_header="IP_ADDRESS",
            )

        self.assertEqual(warnings, [])
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["columns"]["name"], "lab")
        self.assertEqual(records[0]["columns"]["interface"], "if1")

    def test_reports_missing_header(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text("name,range\nlab,10.0.0.0/8\n", encoding="utf-8")

            records, warnings = whoisip.load_interface_database(
                database,
                ip_column_header="ip_address",
            )

        self.assertEqual(records, [])
        self.assertIn("column header 'ip_address' not found", warnings[0])

    def test_parser_accepts_database_and_proxy_options(self):
        args = whoisip.build_parser().parse_args([
            "--dbfilepath",
            "networks.csv",
            "--ip-column-header",
            "ip_address",
            "--proxy",
            "--proxy-host",
            "proxy.example.com",
            "--proxy-port",
            "8080",
            "-m",
        ])

        self.assertEqual(args.dbfilepath, Path("networks.csv"))
        self.assertEqual(args.ip_column_header, "ip_address")
        self.assertTrue(args.proxy)
        self.assertEqual(args.proxy_host, "proxy.example.com")
        self.assertEqual(args.proxy_port, 8080)


if __name__ == "__main__":
    unittest.main()
