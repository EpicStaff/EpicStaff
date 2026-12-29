"""Unit tests for scripts/envtool.py --update (standard library unittest; envtool needs PyYAML).

Run from the repo root:  python -m unittest scripts/test_envtool.py
"""

import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import envtool
from src.shared.humanize import to_time

SCHEMA = {
    "groups": {
        "crew": {
            "vars": {
                "CREW_LOG_LEVEL": {
                    "description": "Log level for crew.",
                    "default": {"prod": "INFO", "dev": "DEBUG"},
                },
                "CREW_PORT": {"description": "Crew port.", "default": 8000},
            }
        },
        "secrets": {
            "vars": {
                "DB_PASSWORD": {
                    "description": "Database password.",
                    "default": {"dev": "root_password"},
                },
            }
        },
    }
}
TODAY = date(2026, 1, 2)


class UpdateEnvFileTest(unittest.TestCase):
    def setUp(self):
        self.env_file = Path(tempfile.mkdtemp()) / ".env"

    def update(self, text: str, target: str = "prod"):
        self.env_file.write_text(text, encoding="utf-8", newline="")
        return envtool.update_env_file(SCHEMA, target, self.env_file, TODAY)

    def test_keeps_existing_lines_and_appends_missing_with_the_profile_default(self):
        original = "# my notes\nCREW_LOG_LEVEL=WARNING  # tuned by hand\n\nOTHER=1\n"
        added, needs_value = self.update(original)
        self.assertEqual(added, ["CREW_PORT"])
        self.assertEqual(needs_value, ["DB_PASSWORD"])
        text = self.env_file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(original))
        self.assertEqual(
            text[len(original) :],
            "\n# Added by envtool --update on 2026-01-02 (prod defaults)\n"
            "\n# Crew port.\nCREW_PORT=8000\n"
            "\n# Database password.\n# DB_PASSWORD=<enter your value>\n",
        )

    def test_dev_profile_uses_dev_defaults(self):
        added, needs_value = self.update("CREW_PORT=1\n", target="dev")
        self.assertEqual(added, ["CREW_LOG_LEVEL", "DB_PASSWORD"])
        self.assertEqual(needs_value, [])
        text = self.env_file.read_text(encoding="utf-8")
        self.assertIn("(dev defaults)", text)
        self.assertIn("\nCREW_LOG_LEVEL=DEBUG\n", text)
        self.assertIn("\nDB_PASSWORD=root_password\n", text)

    def test_prod_profile_uses_prod_defaults(self):
        self.update("CREW_PORT=1\nDB_PASSWORD=secret\n")
        self.assertIn("\nCREW_LOG_LEVEL=INFO\n", self.env_file.read_text(encoding="utf-8"))

    def test_export_prefix_counts_as_set(self):
        added, _ = self.update("export CREW_LOG_LEVEL=INFO\n  export CREW_PORT = 1\n")
        self.assertEqual(added, [])

    def test_commented_variable_counts_as_missing(self):
        added, _ = self.update("# CREW_PORT=9000\nCREW_LOG_LEVEL=INFO\nDB_PASSWORD=x\n")
        self.assertEqual(added, ["CREW_PORT"])
        self.assertTrue(self.env_file.read_text(encoding="utf-8").endswith("\nCREW_PORT=8000\n"))

    def test_required_placeholder_already_present_is_reported_but_not_appended_again(self):
        original = "CREW_LOG_LEVEL=INFO\nCREW_PORT=1\n# DB_PASSWORD=<enter your value>\n"
        added, needs_value = self.update(original)
        self.assertEqual((added, needs_value), ([], ["DB_PASSWORD"]))
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), original)

    def test_exported_required_placeholder_is_not_appended_again(self):
        original = "CREW_LOG_LEVEL=INFO\nCREW_PORT=1\n# export DB_PASSWORD=<enter your value>\n"
        self.assertEqual(self.update(original), ([], ["DB_PASSWORD"]))
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), original)

    def test_byte_order_mark_does_not_hide_the_first_variable(self):
        original = "﻿CREW_LOG_LEVEL=INFO\nCREW_PORT=1\nDB_PASSWORD=x\n"
        self.assertEqual(self.update(original), ([], []))
        self.assertEqual(self.env_file.read_bytes(), original.encode())

    def test_nothing_to_add_leaves_the_file_byte_identical(self):
        original = "CREW_LOG_LEVEL=INFO\r\nCREW_PORT=1\r\nDB_PASSWORD=x"
        self.assertEqual(self.update(original), ([], []))
        self.assertEqual(self.env_file.read_bytes(), original.encode())

    def test_file_without_final_newline_and_crlf_endings_stays_consistent(self):
        original = "CREW_LOG_LEVEL=INFO\r\nDB_PASSWORD=x"
        self.update(original)
        data = self.env_file.read_bytes()
        self.assertTrue(data.startswith(original.encode() + b"\r\n"))
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_added_worker_memory_follows_the_worker_counts_in_the_file(self):
        self.env_file.write_text("CHAT_WORKERS=4\nDJANGO_SGI_WORKERS=6\n", encoding="utf-8")
        envtool.update_env_file(real_schema(), "prod", self.env_file, TODAY)
        values = envtool.read_env_values(self.env_file.read_text(encoding="utf-8"))
        self.assertEqual(values["CHAT_MEMORY"], "1536m")
        self.assertEqual(values["DJANGO_MEMORY"], "3584m")

    def test_existing_worker_memory_is_left_untouched_on_update(self):
        self.env_file.write_text("DJANGO_SGI_WORKERS=6\nDJANGO_MEMORY=2g\n", encoding="utf-8")
        envtool.update_env_file(real_schema(), "prod", self.env_file, TODAY)
        values = envtool.read_env_values(self.env_file.read_text(encoding="utf-8"))
        self.assertEqual(values["DJANGO_MEMORY"], "2g")

    def test_override_fills_a_required_variable(self):
        self.env_file.write_text("CREW_LOG_LEVEL=INFO\n", encoding="utf-8")
        added, needs_value = envtool.update_env_file(
            SCHEMA, "prod", self.env_file, TODAY, overrides={"DB_PASSWORD": "generated"}
        )
        self.assertEqual((added, needs_value), (["CREW_PORT", "DB_PASSWORD"], []))
        self.assertTrue(
            self.env_file.read_text(encoding="utf-8").endswith("\nDB_PASSWORD=generated\n")
        )

    def test_override_replaces_an_existing_placeholder_instead_of_skipping_it(self):
        original = "CREW_LOG_LEVEL=INFO\nCREW_PORT=1\n# DB_PASSWORD=<enter your value>\n"
        self.env_file.write_text(original, encoding="utf-8")
        added, _ = envtool.update_env_file(
            SCHEMA, "prod", self.env_file, TODAY, overrides={"DB_PASSWORD": "generated"}
        )
        self.assertEqual(added, ["DB_PASSWORD"])
        text = self.env_file.read_text(encoding="utf-8")
        self.assertEqual(envtool.read_env_values(text)["DB_PASSWORD"], "generated")

    def test_old_audit_switch_carries_into_the_session_switch_only(self):
        schema = {
            "groups": {
                "auditor": {
                    "vars": {
                        name: {"description": "Switch.", "default": {"prod": False, "dev": True}}
                        for name in ("SESSION_AUDIT_TRAIL_ENABLED", "USER_AUDIT_TRAIL_ENABLED")
                    }
                }
            }
        }
        self.env_file.write_text("AUDIT_TRAIL_ENABLED=true\n", encoding="utf-8")

        added, _ = envtool.update_env_file(schema, "prod", self.env_file, TODAY)

        self.assertEqual(added, ["SESSION_AUDIT_TRAIL_ENABLED", "USER_AUDIT_TRAIL_ENABLED"])
        values = envtool.read_env_values(self.env_file.read_text(encoding="utf-8"))
        self.assertEqual(values["SESSION_AUDIT_TRAIL_ENABLED"], "true")
        # The user trail collects new personal data: the operator opts in to it.
        self.assertEqual(values["USER_AUDIT_TRAIL_ENABLED"], "False")

    def test_without_the_old_audit_switch_the_new_ones_get_their_default(self):
        schema = {
            "groups": {
                "auditor": {
                    "vars": {
                        "USER_AUDIT_TRAIL_ENABLED": {
                            "description": "Switch.",
                            "default": {"prod": False, "dev": True},
                        }
                    }
                }
            }
        }
        self.env_file.write_text("# AUDIT_TRAIL_ENABLED=true\n", encoding="utf-8")

        envtool.update_env_file(schema, "prod", self.env_file, TODAY)

        values = envtool.read_env_values(self.env_file.read_text(encoding="utf-8"))
        self.assertEqual(values["USER_AUDIT_TRAIL_ENABLED"], "False")

    def test_summary(self):
        self.assertEqual(envtool.update_summary([], []), "nothing to add")
        self.assertEqual(
            envtool.update_summary(["A", "B"], ["C"]), "added 2: A, B; needs a value: C"
        )
        self.assertEqual(envtool.update_summary([], ["C"]), "needs a value: C")


class GenerateEnvFileTest(unittest.TestCase):
    def test_override_replaces_the_default(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        schema_file = envtool.BASE_DIR / "env.yaml"
        envtool.generate_env_file(
            SCHEMA, "prod", schema_file, env_file, overrides={"CREW_LOG_LEVEL": "WARNING"}
        )
        text = env_file.read_text(encoding="utf-8")
        self.assertIn("\nCREW_LOG_LEVEL=WARNING\n", text)
        self.assertIn("\n# DB_PASSWORD=<enter your value>\n", text)


class EnvFileValuesTest(unittest.TestCase):
    def setUp(self):
        self.env_file = Path(tempfile.mkdtemp()) / ".env"

    def test_read_handles_export_quotes_comments_and_spaces(self):
        text = "﻿export A = 'x y'\nB=2  # note\n# C=3\nD=\"q\"\nE=a#b\nF='x # y'\n"
        text += "G=\"root_password\" # c\nI='x # y' # z\n"
        self.assertEqual(
            envtool.read_env_values(text),
            {
                "A": "x y",
                "B": "2",
                "D": "q",
                "E": "a#b",
                "F": "x # y",
                "G": "root_password",
                "I": "x # y",
            },
        )

    def test_rewrite_of_a_quoted_value_with_a_comment_keeps_the_comment(self):
        self.env_file.write_text("CHAT_ENABLED='x # y' # z\n", encoding="utf-8")
        envtool.rewrite_env_values(self.env_file, {"CHAT_ENABLED": "true"})
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), "CHAT_ENABLED=true # z\n")

    def test_rewrite_changes_only_the_value_and_keeps_crlf_bom_and_comments(self):
        original = "﻿# keep\r\nexport CHAT_ENABLED=false  # was off\r\nOTHER=1\r\n"
        self.env_file.write_bytes(original.encode())
        envtool.rewrite_env_values(self.env_file, {"CHAT_ENABLED": "true"})
        self.assertEqual(self.env_file.read_bytes(), original.replace("=false", "=true").encode())

    def test_rewrite_fills_a_placeholder_and_appends_a_missing_name(self):
        self.env_file.write_text("# DB_PASSWORD=<enter your value>\nA=1\n", encoding="utf-8")
        envtool.rewrite_env_values(self.env_file, {"DB_PASSWORD": "s3cret", "NEW": "v"})
        text = self.env_file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("DB_PASSWORD=s3cret\nA=1\n"))
        self.assertTrue(text.endswith("\nNEW=v\n"))

    def test_rewrite_keeps_the_file_mode(self):
        self.env_file.write_text("A=1\n", encoding="utf-8")
        self.env_file.chmod(0o600)
        envtool.rewrite_env_values(self.env_file, {"A": "2"})
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)

    def test_rewrite_through_a_symlink_keeps_the_link(self):
        target = self.env_file.with_name("real.env")
        target.write_text("A=1\n", encoding="utf-8")
        self.env_file.symlink_to(target)
        envtool.rewrite_env_values(self.env_file, {"A": "2"})
        self.assertTrue(self.env_file.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "A=2\n")

    def test_private_files_are_created_owner_only_whatever_the_umask(self):
        previous = os.umask(0)
        try:
            path = self.env_file.with_name("secret.env")
            path.write_text("old\n", encoding="utf-8")
            path.chmod(0o644)
            envtool.write_private(path, b"A=1\n")
        finally:
            os.umask(previous)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.read_bytes(), b"A=1\n")

    def test_failed_rewrite_leaves_the_file_and_no_temporary_behind(self):
        self.env_file.write_text("A=1\n", encoding="utf-8")
        with (
            mock.patch.object(envtool.os, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            envtool.rewrite_env_values(self.env_file, {"A": "2"})
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), "A=1\n")
        self.assertEqual(sorted(path.name for path in self.env_file.parent.iterdir()), [".env"])

    def test_rewrite_of_a_file_without_final_newline(self):
        self.env_file.write_text("A=1", encoding="utf-8")
        envtool.rewrite_env_values(self.env_file, {"NEW": "v"})
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), "A=1\nNEW=v\n")


def real_schema() -> dict:
    return envtool.load_schema(envtool.BASE_DIR / "env.yaml")


class SecretTest(unittest.TestCase):
    def test_secrets_are_letters_and_digits(self):
        for name in envtool.GENERATED_SECRETS:
            if name != "OPENSEARCH_PASSWORD":
                self.assertRegex(envtool.generate_secret(name), r"^[A-Za-z0-9]{32,}$", name)

    def test_opensearch_password_meets_the_strength_policy(self):
        for _ in range(50):
            value = envtool.generate_secret("OPENSEARCH_PASSWORD")
            self.assertRegex(value, r"^[A-Za-z0-9_]{8,}$")
            for pattern in (r"[A-Z]", r"[a-z]", r"[0-9]", r"_"):
                self.assertRegex(value, pattern)

    def test_avatar_signing_secret_is_hex(self):
        # nginx pastes it literally into its config, so env.yaml allows hex only.
        self.assertRegex(envtool.generate_secret("AVATAR_URL_SIGNING_SECRET"), r"^[0-9a-f]{64}$")

    def test_two_calls_differ(self):
        self.assertNotEqual(
            envtool.generate_secret("DB_PASSWORD"), envtool.generate_secret("DB_PASSWORD")
        )

    def test_production_usernames_differ_from_dev_defaults(self):
        dev_defaults = envtool.target_defaults(real_schema(), "dev")
        for name, value in envtool.PRODUCTION_USERNAMES.items():
            self.assertNotEqual(value, dev_defaults[name], name)


class FeatureProfilesTest(unittest.TestCase):
    def test_parse_tolerates_spaces_none_and_empty(self):
        self.assertEqual(envtool.parse_profiles("dev, chat"), ["dev", "chat"])
        self.assertEqual(envtool.parse_profiles("none"), [])
        self.assertEqual(envtool.parse_profiles(""), [])

    def test_local_keeps_dev_and_unknown_profiles(self):
        values = envtool.feature_values(
            {
                "CHAT_ENABLED": False,
                "SESSION_AUDIT_TRAIL_ENABLED": True,
                "USER_AUDIT_TRAIL_ENABLED": True,
                "PLUGINS_ENABLED": False,
                "REALTIME_ENABLED": False,
                "monitoring": False,
            },
            "mcp,dev,chat",
            local=True,
        )
        self.assertEqual(
            values,
            {
                "CHAT_ENABLED": "false",
                "SESSION_AUDIT_TRAIL_ENABLED": "true",
                "USER_AUDIT_TRAIL_ENABLED": "true",
                "PLUGINS_ENABLED": "false",
                "REALTIME_ENABLED": "false",
                "COMPOSE_PROFILES": "mcp,dev,auditor",
            },
        )

    def test_production_with_nothing_enabled_writes_none(self):
        values = envtool.feature_values(
            {
                "CHAT_ENABLED": False,
                "SESSION_AUDIT_TRAIL_ENABLED": False,
                "USER_AUDIT_TRAIL_ENABLED": False,
                "PLUGINS_ENABLED": False,
                "REALTIME_ENABLED": False,
                "monitoring": False,
            },
            "chat,auditor,plugins,realtime",
            local=False,
        )
        self.assertEqual(values["COMPOSE_PROFILES"], "none")

    def test_production_drops_the_dev_profile(self):
        values = envtool.feature_values(
            {
                "CHAT_ENABLED": True,
                "SESSION_AUDIT_TRAIL_ENABLED": False,
                "USER_AUDIT_TRAIL_ENABLED": False,
                "PLUGINS_ENABLED": False,
                "REALTIME_ENABLED": False,
                "monitoring": False,
            },
            "dev,auditor",
            local=False,
        )
        self.assertEqual(values["COMPOSE_PROFILES"], "chat")

    def test_local_adds_dev_when_missing(self):
        values = envtool.feature_values(
            {
                "CHAT_ENABLED": True,
                "SESSION_AUDIT_TRAIL_ENABLED": False,
                "USER_AUDIT_TRAIL_ENABLED": False,
                "PLUGINS_ENABLED": True,
                "REALTIME_ENABLED": True,
                "monitoring": False,
            },
            "none",
            local=True,
        )
        self.assertEqual(values["COMPOSE_PROFILES"], "dev,chat,plugins,realtime")

    def test_auditor_profile_on_when_either_audit_switch_on(self):
        for session, user in ((True, False), (False, True), (True, True)):
            values = envtool.feature_values(
                {
                    "CHAT_ENABLED": False,
                    "SESSION_AUDIT_TRAIL_ENABLED": session,
                    "USER_AUDIT_TRAIL_ENABLED": user,
                    "PLUGINS_ENABLED": False,
                    "REALTIME_ENABLED": False,
                    "monitoring": False,
                },
                "none",
                local=False,
            )
            self.assertEqual(values["COMPOSE_PROFILES"], "auditor", (session, user))

    def test_monitoring_is_its_profile_alone_and_writes_no_flag(self):
        enabled = {feature.key: False for feature in envtool.FEATURES}
        enabled["monitoring"] = True
        values = envtool.feature_values(enabled, "none", local=False)
        self.assertEqual(values["COMPOSE_PROFILES"], "monitoring")
        self.assertNotIn("MONITORING_ENABLED", values)

    def test_turning_monitoring_off_removes_its_profile_and_keeps_unknown_ones(self):
        enabled = {feature.key: False for feature in envtool.FEATURES}
        enabled["CHAT_ENABLED"] = True
        values = envtool.feature_values(enabled, "chat,monitoring,custom", local=False)
        self.assertEqual(values["COMPOSE_PROFILES"], "custom,chat")

    def test_memory_fit_counts_every_exporter_with_the_monitoring_profile(self):
        enabled = {feature.key: False for feature in envtool.FEATURES}
        enabled["monitoring"] = True
        self.assertEqual(envtool.enabled_profiles(enabled), ["monitoring"])
        monitoring_services = {
            service
            for service, (_, _, profile) in envtool.FIXED_LIMITS.items()
            if profile == "monitoring"
        }
        self.assertIn("chatdb_exporter", monitoring_services)
        self.assertIn("opensearch_exporter", monitoring_services)


class ProductionValuesTest(unittest.TestCase):
    def test_url_is_normalised_and_server_name_drops_the_port(self):
        values = envtool.production_values("HTTPS://Host.example.com:8443/", "nginx-tls", "v1.3.0")
        for name in (
            "DJANGO_FRONTEND_BASE_URL",
            "CHAT_PUBLIC_BASE_URL",
            "WEBHOOK_PUBLIC_BASE_URL",
            "DJANGO_CORS_ALLOWED_ORIGINS",
        ):
            self.assertEqual(values[name], "https://host.example.com:8443", name)
        self.assertEqual(values["NGINX_SERVER_NAME"], "host.example.com")
        self.assertEqual(values["IMAGE_TAG"], "v1.3.0")

    def test_url_with_a_path_query_or_no_scheme_is_refused(self):
        for url in (
            "https://host.example.com/app",
            "https://host.example.com/?a=1",
            "host.example.com",
            "ftp://host",
            "https://",
        ):
            with self.assertRaises(ValueError, msg=url):
                envtool.normalize_public_url(url)

    def test_serving_modes(self):
        self.assertEqual(
            envtool.production_values("https://host", "proxy-tls", "v1")["NGINX_SSL_MODE"], "off"
        )
        plain = envtool.production_values("http://10.0.0.5", "http", "v1")
        self.assertEqual(
            (
                plain["NGINX_SSL_MODE"],
                plain["NGINX_HSTS_ENABLED"],
                plain["DJANGO_REFRESH_COOKIE_SECURE"],
            ),
            ("off", "false", "false"),
        )
        tls = envtool.production_values("https://host", "nginx-tls", "v1")
        self.assertEqual(
            (tls["NGINX_SSL_MODE"], tls["NGINX_HSTS_ENABLED"], tls["DJANGO_REFRESH_COOKIE_SECURE"]),
            ("on", "true", "true"),
        )

    def test_scheme_must_match_the_serving_mode(self):
        with self.assertRaises(ValueError):
            envtool.check_scheme_matches("http://host", "nginx-tls")
        with self.assertRaises(ValueError):
            envtool.check_scheme_matches("http://host", "proxy-tls")
        with self.assertRaises(ValueError):
            envtool.production_values("https://host", "http", "v1")

    def test_latest_and_blank_tags_are_refused(self):
        for tag in ("latest", " LATEST ", ""):
            with self.assertRaises(ValueError, msg=tag):
                envtool.validate_image_tag(tag)
        self.assertEqual(envtool.validate_image_tag(" v1.3.0 "), "v1.3.0")

    def test_fixed_values_and_usernames_are_included(self):
        values = envtool.production_values("https://host", "nginx-tls", "v1")
        self.assertEqual(values["DJANGO_AUTH_URL"], "http://django:8000")
        self.assertEqual(values["DB_USER"], "epicstaff")


# The cases django_app's and nginx's validators share, judged with EpicStaff at this origin.
SHARED_CASES_FILE = envtool.BASE_DIR / "shared" / "plugin_host_template_cases.txt"
SHARED_CASES_EPICSTAFF = "https://epicstaff.example.com"


def shared_host_template_cases() -> list[tuple[str, str]]:
    """`(verdict, template)` per case; the rule a refusal names is for django_app's messages."""
    cases = []
    for line in SHARED_CASES_FILE.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        verdict, template = line.split(" ")[0], line.split(" ")[-1]
        cases.append((verdict, "" if template == "<empty>" else template))
    return cases


class PluginsHostTemplateTest(unittest.TestCase):
    def test_suggestion_is_a_flat_template_beside_epicstaff(self):
        for public_url, suggestion in (
            ("https://es.example.com", "{id}-app.example.com"),
            ("https://es.example.com:8443", "{id}-app.example.com"),
            ("https://staff.acme.com", "{id}-app.acme.com"),
            ("https://acme.com", "{id}-app.acme.com"),
            ("https://acme.co.uk", "{id}-app.acme.co.uk"),
            ("https://staff.acme.co.uk", "{id}-app.acme.co.uk"),
            ("https://shop.acme.com.au", "{id}-app.acme.com.au"),
            ("https://acme.com.au", "{id}-app.acme.com.au"),
            ("https://a.b.acme.co.uk", "{id}-app.b.acme.co.uk"),
            ("http://epicstaff.localhost", "{id}-app.epicstaff.localhost"),
            ("https://shop-app.example.com", "{id}.plugins.example.com"),
        ):
            with self.subTest(public_url=public_url):
                self.assertEqual(envtool.suggested_plugins_host_template(public_url), suggestion)
                envtool.validate_plugins_host_template(suggestion, public_url)

    def test_a_two_label_parent_under_a_three_label_host_comes_with_a_note(self):
        for public_url, noted in (
            ("https://staff.acme.com", True),
            ("https://myorg.github.io", True),
            ("https://acme.com", False),
            ("https://acme.co.uk", False),
            ("https://staff.acme.co.uk", False),
            ("http://epicstaff.localhost", False),
        ):
            with self.subTest(public_url=public_url):
                note = envtool.plugins_parent_note(public_url)
                self.assertEqual(note is not None, noted)
                if noted:
                    self.assertIn("not a shared suffix such as co.uk or github.io", note)

    def test_without_an_affix_the_zone_is_the_parent_and_every_name_under_it(self):
        for host, covered in (
            ("plugins.example.com", True),
            ("weather.plugins.example.com", True),
            ("a.b.plugins.example.com", True),
            (".plugins.example.com", True),
            ("a..plugins.example.com", True),
            ("..plugins.example.com", True),
            ("example.com", False),
            ("xplugins.example.com", False),
        ):
            with self.subTest(host=host):
                self.assertEqual(
                    envtool.template_covers("", "", "plugins.example.com", host), covered
                )

    def test_valid_templates_are_normalised(self):
        for template, expected in (
            (" {id}-app.example.com ", "{id}-app.example.com"),
            ("{ID}.Plugins.Example.com.", "{id}.plugins.example.com"),
            ("app-{id}.example.com", "app-{id}.example.com"),
            ("ab{id}.example.com", "ab{id}.example.com"),
            ("{id}-" + "a" * 30 + ".example.com", "{id}-" + "a" * 30 + ".example.com"),
        ):
            with self.subTest(template=template):
                self.assertEqual(
                    envtool.validate_plugins_host_template(template, "https://es.example.com"),
                    expected,
                )

    def test_the_shared_template_cases(self):
        for verdict, template in shared_host_template_cases():
            with self.subTest(template=template, verdict=verdict):
                if verdict == "accept":
                    envtool.validate_plugins_host_template(template, SHARED_CASES_EPICSTAFF)
                else:
                    with self.assertRaises(ValueError):
                        envtool.validate_plugins_host_template(template, SHARED_CASES_EPICSTAFF)

    def test_templates_that_name_epicstaff_or_another_site_are_refused(self):
        for template in ("{id}.example.com", "{id}.es.example.com", "{id}-app.example.net"):
            with self.subTest(template=template), self.assertRaises(ValueError):
                envtool.validate_plugins_host_template(template, "https://es.example.com")

    def test_update_writes_the_template_of_an_earlier_plugins_base_domain(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        env_file.write_text("PLUGINS_BASE_DOMAIN=plugins.acme.com\n", encoding="utf-8")
        envtool.update_env_file(real_schema(), "prod", env_file, TODAY)
        values = envtool.read_env_values(env_file.read_text(encoding="utf-8"))
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}.plugins.acme.com")
        self.assertEqual(values["PLUGINS_BASE_DOMAIN"], "plugins.acme.com")

    def test_update_takes_the_default_template_without_an_earlier_base_domain(self):
        for target, default in (
            ("prod", "{id}-app.example.invalid"),
            ("dev", "{id}.plugins.epicstaff.localhost"),
        ):
            with self.subTest(target=target):
                env_file = Path(tempfile.mkdtemp()) / ".env"
                env_file.write_text("PLUGINS_BASE_DOMAIN=\n", encoding="utf-8")
                envtool.update_env_file(real_schema(), target, env_file, TODAY)
                values = envtool.read_env_values(env_file.read_text(encoding="utf-8"))
                self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], default)

    def test_update_leaves_a_set_template_alone(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        text = "PLUGINS_BASE_DOMAIN=plugins.acme.com\nPLUGINS_HOST_TEMPLATE={id}-app.acme.com\n"
        env_file.write_text(text, encoding="utf-8")
        envtool.update_env_file(real_schema(), "prod", env_file, TODAY)
        written = env_file.read_text(encoding="utf-8")
        self.assertTrue(written.startswith(text))
        self.assertNotIn("PLUGINS_HOST_TEMPLATE=", written[len(text) :])


class SchemaCoverageTest(unittest.TestCase):
    def test_every_production_required_variable_is_generated_asked_or_filled(self):
        self.assertEqual(envtool.production_coverage_gaps(real_schema()), [])

    def test_every_name_the_wizard_writes_exists_in_the_schema(self):
        written = set(envtool.production_values("https://host", "nginx-tls", "v1"))
        written |= set(envtool.GENERATED_SECRETS) | {"COMPOSE_PROFILES"}
        written |= set(envtool.RETENTION_DAYS)
        for group in (*envtool.SERVING_MODES.values(), *envtool.SERVER_SIZE_VALUES.values()):
            written |= set(group)
        for feature in envtool.FEATURES:
            written |= {name for name in (feature.flag, *feature.settings) if name}
        written |= set(envtool.advanced_values(None, "5m", "INFO", ALL_ON, real_schema(), {}))
        known = set(envtool.target_defaults(real_schema(), "prod"))
        self.assertEqual(sorted(written - known), [])

    def test_a_new_required_variable_is_reported(self):
        schema = {"groups": {"new": {"vars": {"BRAND_NEW": {"default": {"dev": "x"}}}}}}
        self.assertEqual(envtool.production_coverage_gaps(schema), ["BRAND_NEW"])


# Production: Conversations on, the rest off, advanced settings declined.
DECLINE_ADVANCED_ANSWERS = [
    "https://es.example.com", "1", "y", "n", "n", "n", "n", "n", "n", "v1", "1", "n"
]  # fmt: skip
NO_FEATURES_DECLINE_ADVANCED_ANSWERS = [
    "https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "n"
]  # fmt: skip
NO_FEATURES_ADVANCED_ANSWERS = [
    "https://es.example.com",
    "1",
    "n",
    "n",
    "n",
    "n",
    "n",
    "n",
    "v1",
    "1",
    "y",
]


class SetupWizardTest(unittest.TestCase):
    def setUp(self):
        self.env_file = Path(tempfile.mkdtemp()) / ".env"
        self.schema = real_schema()
        # Production sizes the server from the CPU count; the test machine's must not matter.
        cpu_count_patch = mock.patch.object(envtool, "detect_cpu_count", return_value=2)
        self.cpu_count = cpu_count_patch.start()
        self.addCleanup(cpu_count_patch.stop)
        # Production fits the memory limits to the RAM; 64 GiB fits every size and feature.
        memory_patch = mock.patch.object(envtool, "detect_memory_mb", return_value=65536)
        self.memory_mb = memory_patch.start()
        self.addCleanup(memory_patch.stop)

    def run_setup(self, target: str, answers: list) -> tuple[dict[str, str], str]:
        output = io.StringIO()
        with mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(output):
            envtool.run_setup(self.schema, target, self.env_file)
        return envtool.read_env_values(self.env_file.read_text(encoding="utf-8")), output.getvalue()

    def test_local_new_file_asks_only_features(self):
        values, _ = self.run_setup("dev", ["n", "y", "y", "", "n", "n"])
        self.assertEqual(values["CHAT_ENABLED"], "false")
        self.assertEqual(values["SESSION_AUDIT_TRAIL_ENABLED"], "true")
        self.assertEqual(values["USER_AUDIT_TRAIL_ENABLED"], "true")
        self.assertEqual(values["COMPOSE_PROFILES"], "dev,auditor")
        self.assertEqual(values["DB_PASSWORD"], "root_password")
        self.assertEqual(values["PLUGINS_ENABLED"], "false")
        for name in envtool.PLUGIN_SECRETS:
            self.assertRegex(values[name], r"^[A-Za-z0-9]{32,}$", name)

    def test_local_plugins_use_the_localhost_host_django_accepts(self):
        values, output = self.run_setup("dev", ["n", "y", "y", "y", "n", "n"])
        self.assertEqual(values["COMPOSE_PROFILES"], "dev,auditor,plugins")
        self.assertEqual(values["DJANGO_FRONTEND_BASE_URL"], "http://epicstaff.localhost")
        self.assertEqual(values["NGINX_SERVER_NAME"], "epicstaff.localhost")
        self.assertIn("http://epicstaff.localhost", output)

    def test_production_with_plugins_suggests_a_flat_template_that_enter_accepts(self):
        values, output = self.run_setup(
            "prod",
            ["https://es.example.com", "1", "n", "n", "n", "y", "n", "n", "", "v1", "1", "n"],
        )
        self.assertEqual(values["PLUGINS_ENABLED"], "true")
        self.assertEqual(values["COMPOSE_PROFILES"], "plugins")
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}-app.example.com")
        for name in envtool.PLUGIN_SECRETS:
            self.assertRegex(values[name], r"^[A-Za-z0-9]{32,}$", name)
        self.assertIn("Enter for {id}-app.example.com", output)
        self.assertIn("under example.com: it must be a domain you control", output)
        self.assertIn("Point *.example.com at this server", output)

    def test_production_with_plugins_takes_another_template_after_refusing_bad_ones(self):
        values, output = self.run_setup(
            "prod",
            [
                "https://es.example.com", "1", "n", "n", "n", "y", "n", "n",
                "{id}.plugins.invalid", "plugins.example.com", "{id}.example.com",
                "{id}-app.example.net", "{ID}.Plugins.Example.com.", "v1", "1", "n",
            ],
        )  # fmt: skip
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}.plugins.example.com")
        self.assertIn("is a placeholder", output)
        self.assertIn("Put {id} once, in the first label", output)
        self.assertIn("es.example.com would be a plugin host", output)
        self.assertIn("are not one site", output)
        self.assertIn("Point *.plugins.example.com at this server", output)

    def test_plugins_stay_off_for_an_ip_or_plain_http_host(self):
        for public_url in ("http://10.0.0.5", "http://es.example.com"):
            self.env_file.unlink(missing_ok=True)
            values, output = self.run_setup(
                "prod", [public_url, "3", "n", "n", "n", "y", "n", "n", "v1", "1", "n"]
            )
            self.assertEqual(values["PLUGINS_ENABLED"], "false", public_url)
            self.assertNotIn("plugins", values["COMPOSE_PROFILES"])
            self.assertIn("Plugins stay off", output)

    def test_plugins_over_plain_http_need_localhost_hosts(self):
        values, output = self.run_setup(
            "prod",
            [
                "http://es.localhost", "3", "n", "n", "n", "y", "n", "n",
                "{id}-app.example.com", "", "v1", "1", "n",
            ],
        )  # fmt: skip
        self.assertIn("must end in .localhost", output)
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}-app.es.localhost")
        self.assertNotIn("Point *.", output)

    def test_turning_plugins_on_fills_missing_secrets_and_keeps_set_ones(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        text = text.replace(
            "\nPLUGINS_DB_ADMIN_PASSWORD=none\n", "\nPLUGINS_DB_ADMIN_PASSWORD=keepme123\n"
        )
        self.env_file.write_text(text, encoding="utf-8")
        # The dev template default is valid, so it is not asked again.
        values, _ = self.run_setup("dev", ["1", "", "", "", "y", "", ""])
        self.assertEqual(values["PLUGINS_ENABLED"], "true")
        self.assertEqual(values["COMPOSE_PROFILES"], "dev,chat,auditor,plugins,realtime")
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}.plugins.epicstaff.localhost")
        self.assertEqual(values["DJANGO_FRONTEND_BASE_URL"], "http://epicstaff.localhost")
        self.assertEqual(values["PLUGINS_DB_ADMIN_PASSWORD"], "keepme123")
        self.assertRegex(values["PLUGINS_NODE_KEY"], r"^[A-Za-z0-9]{32,}$")

    def test_add_missing_settings_locally_generates_plugin_secrets(self):
        self.env_file.write_text("IMAGE_TAG=latest\n", encoding="utf-8")
        values, _ = self.run_setup("dev", ["3"])
        for name in envtool.PLUGIN_SECRETS:
            self.assertRegex(values[name], r"^[A-Za-z0-9]{32,}$", name)

    def test_production_new_file(self):
        values, output = self.run_setup(
            "prod",
            [
                "https://es.example.com",
                "1",
                "y",
                "n",
                "n",
                "n",
                "n",
                "n",
                "latest",
                "v1.3.0",
                "3",
                "n",
            ],
        )
        self.assertNotRegex(
            self.env_file.read_text(encoding="utf-8"), r"(?m)^# \w+=<enter your value>$"
        )
        self.assertEqual(values["IMAGE_TAG"], "v1.3.0")
        for name in envtool.RETENTION_DAYS:
            self.assertEqual(values[name], "90", name)
        self.assertEqual(values["NGINX_SSL_MODE"], "on")
        self.assertEqual(values["NGINX_SERVER_NAME"], "es.example.com")
        self.assertEqual(values["COMPOSE_PROFILES"], "chat")
        self.assertEqual(values["CHAT_ENABLED"], "true")
        self.assertEqual(values["DB_USER"], "epicstaff")
        self.assertRegex(values["DJANGO_API_KEY"], r"^[A-Za-z0-9]{32,}$")
        for name in envtool.production_required(self.schema):
            self.assertTrue(values.get(name), name)
        self.assertIn("create_superadmin", output)
        self.assertIn("src/nginx/certs", output)

    def test_wizard_files_are_private(self):
        self.run_setup(
            "prod", ["https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)

    def test_wizard_header_warns_against_plain_regeneration(self):
        self.run_setup(
            "prod", ["https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        header = self.env_file.read_text(encoding="utf-8").split("\n# Deploy\n")[0]
        self.assertIn("envtool.py --setup", header)
        self.assertIn("overwrites this file", header)
        self.assertNotIn("Regenerate it with", header)

    def test_proxy_in_front_points_at_the_trusted_proxies_not_the_proxy_count(self):
        # Behind a load balancer the client address comes from nginx's real-IP module, which is on
        # whenever NGINX_TRUSTED_PROXIES lists an address: there is no switch to generate. Raising
        # DJANGO_NUM_PROXIES instead would let a direct caller choose its own throttle identity.
        proxy_values, behind_proxy = self.run_setup(
            "prod", ["https://es.example.com", "2", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        # The wizard does not know the load balancer's address, so it leaves nginx trusting no
        # proxy: without the hint every visitor would share the balancer's address.
        self.assertEqual(proxy_values["NGINX_TRUSTED_PROXIES"], "none")
        self.assertNotIn("NGINX_REAL_IP_ENABLED", proxy_values)
        self.assertIn("NGINX_TRUSTED_PROXIES", behind_proxy)
        self.assertNotIn("DJANGO_NUM_PROXIES", behind_proxy)
        self.env_file.unlink()
        _, nginx_tls = self.run_setup(
            "prod", ["https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        self.assertNotIn("DJANGO_NUM_PROXIES", nginx_tls)

    def test_production_advanced_settings(self):
        values, _ = self.run_setup(
            "prod",
            [
                "https://es.example.com",
                "1",
                "y",
                "n",
                "n",
                "n",
                "n",
                "n",
                "v1",
                "1",
                "y",
                "3",
                "3",
                "1",
            ],
        )
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "6")
        self.assertEqual(values["DJANGO_DB_POOL_MAX_SIZE"], "15")
        self.assertEqual(values["CHAT_WORKERS"], "4")
        self.assertEqual(values["SANDBOX_MAX_EXECUTION_TIMEOUT"], "2h")
        self.assertEqual(values["CREW_CODE_RESULT_TIMEOUT"], "130m")
        self.assertEqual(values["DJANGO_LOG_LEVEL"], "DEBUG")

    def test_production_sizes_the_server_from_its_cpus(self):
        answers = DECLINE_ADVANCED_ANSWERS
        expected = {
            2: ("1", "1", "Detected 2 CPUs: using the Small server size"),
            4: ("3", "2", "Detected 4 CPUs: using the Medium server size"),
            7: ("3", "2", "Detected 7 CPUs: using the Medium server size"),
            8: ("6", "4", "Detected 8 CPUs: using the Large server size"),
            16: ("6", "4", "Detected 16 CPUs: using the Large server size"),
            None: ("1", "1", "Could not detect the CPUs: using the Small server size"),
        }
        for cpu_count, (workers, chat_workers, note) in expected.items():
            with self.subTest(cpu_count=cpu_count):
                self.env_file.unlink(missing_ok=True)
                self.cpu_count.return_value = cpu_count
                values, output = self.run_setup("prod", answers)
                self.assertEqual(values["DJANGO_SGI_WORKERS"], workers)
                self.assertEqual(values["CHAT_WORKERS"], chat_workers)
                self.assertIn(note, output)

    def test_advanced_settings_keep_the_detected_size_on_enter_and_take_another_choice(self):
        self.cpu_count.return_value = 4
        # Advanced settings opened: server size, then code time limit 30 minutes, logging INFO.
        opened = ["https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "y"]
        kept, _ = self.run_setup("prod", [*opened, "", "2", "2"])
        self.assertEqual(kept["DJANGO_SGI_WORKERS"], "3")
        self.env_file.unlink()
        overridden, output = self.run_setup("prod", [*opened, "1", "2", "2"])
        self.assertEqual(overridden["DJANGO_SGI_WORKERS"], "1")
        # Every screen after the size question shows the chosen size and no other one.
        screens = output.split("EpicStaff setup")
        after_size = [screen for screen in screens if "Server size: Small" in screen]
        self.assertEqual(len(after_size), 3)  # code time limit, logging, the final screen
        for screen in after_size:
            self.assertIn("Detected 4 CPUs.", screen)
            self.assertNotIn("Medium server size", screen)

    def test_local_setup_ignores_the_cpu_count(self):
        self.cpu_count.return_value = 16
        values, output = self.run_setup("dev", ["n", "y", "y", "", "n", "n"])
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "1")
        self.assertNotIn("CPUs", output)

    def test_tune_rewrites_only_its_lines_and_skips_chat_when_off(self):
        envtool.main(["--env-file", str(self.env_file)])
        original = self.env_file.read_text(encoding="utf-8").splitlines()
        # Tune lists "Keep current" first: medium is 3, five minutes is 2, logging is kept;
        # memory limits are kept (2), but Django's follows the new worker count.
        _, output = self.run_setup("prod", ["2", "3", "2", "1", "2"])
        changed = set(self.env_file.read_text(encoding="utf-8").splitlines()) - set(original)
        self.assertEqual(
            changed,
            {
                "DJANGO_SGI_WORKERS=3",
                "DJANGO_MEMORY=2048m",
                "SANDBOX_MAX_EXECUTION_TIMEOUT=5m",
                "CREW_CODE_RESULT_TIMEOUT=15m",
            },
        )
        self.assertIn("docker compose up -d", output)

    def test_verbose_logging_reminds_to_switch_back(self):
        _, created = self.run_setup(
            "prod",
            [
                "https://es.example.com",
                "1",
                "n",
                "n",
                "n",
                "n",
                "n",
                "n",
                "v1",
                "1",
                "y",
                "1",
                "2",
                "1",
            ],
        )
        self.assertIn("back to INFO", created)
        # Tune lists "Keep current" first, so DEBUG is 2 and WARNING is 4.
        _, tuned = self.run_setup("prod", ["2", "1", "1", "2", "2"])
        self.assertIn("back to INFO", tuned)
        values, quiet = self.run_setup("prod", ["2", "1", "1", "4", "2"])
        self.assertNotIn("back to INFO", quiet)
        self.assertEqual(values["DJANGO_LOG_LEVEL"], "WARNING")
        self.assertEqual(values["CREW_LOG_LEVEL"], "WARNING")

    def test_tune_keeping_everything_leaves_the_file_byte_identical(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        text = text.replace(
            "\nSANDBOX_MAX_EXECUTION_TIMEOUT=30m\n", "\nSANDBOX_MAX_EXECUTION_TIMEOUT=none\n"
        )
        text = text.replace("\nCREW_LOG_LEVEL=DEBUG\n", "\nCREW_LOG_LEVEL=BENCH\n")
        self.env_file.write_text(text, encoding="utf-8")
        self.run_setup("dev", ["2", "1", "1", "1"])
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), text)

    def test_tune_lowers_a_default_execution_timeout_above_the_new_limit(self):
        envtool.main(["--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        self.env_file.write_text(
            text.replace(
                "\nSANDBOX_DEFAULT_EXECUTION_TIMEOUT=5m\n",
                "\nSANDBOX_DEFAULT_EXECUTION_TIMEOUT=10m\n",
            ),
            encoding="utf-8",
        )
        values, _ = self.run_setup("prod", ["2", "1", "2", "1", "2"])
        self.assertEqual(values["SANDBOX_MAX_EXECUTION_TIMEOUT"], "5m")
        self.assertEqual(values["SANDBOX_DEFAULT_EXECUTION_TIMEOUT"], "5m")

    def test_scheme_mismatch_reasks_the_serving_mode(self):
        values, _ = self.run_setup(
            "prod", ["http://10.0.0.5", "1", "3", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        self.assertEqual(values["NGINX_SSL_MODE"], "off")
        self.assertEqual(values["NGINX_HSTS_ENABLED"], "false")

    def test_change_features_rewrites_only_feature_lines(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        original = self.env_file.read_text(encoding="utf-8").splitlines()
        _, output = self.run_setup("dev", ["1", "n", "y", "y", "", "", ""])
        changed = set(self.env_file.read_text(encoding="utf-8").splitlines()) - set(original)
        self.assertEqual(
            changed,
            {
                "CHAT_ENABLED=false",
                "SESSION_AUDIT_TRAIL_ENABLED=true",
                "USER_AUDIT_TRAIL_ENABLED=true",
                "COMPOSE_PROFILES=dev,auditor,realtime",
            },
        )
        self.assertIn("docker compose stop chat chatdb", output)
        self.assertNotIn("stop auditor", output)

    # Features in the wizard's order: Conversations, both audit trails, Plugins, Voice, Monitoring.
    MONITORING_ONLY = ["n", "n", "n", "n", "n", "y"]

    def test_local_monitoring_shows_the_default_grafana_sign_in_and_enter_keeps_it(self):
        values, output = self.run_setup("dev", [*self.MONITORING_ONLY, "", ""])
        self.assertIn("monitoring", values["COMPOSE_PROFILES"].split(","))
        self.assertEqual(values["GRAFANA_ADMIN_USER"], "admin")
        self.assertEqual(values["GRAFANA_ADMIN_PASSWORD"], "grafana_password")
        self.assertIn("Enter for admin", output)
        self.assertIn("Enter for grafana_password", output)
        self.assertIn("Grafana: http://localhost:3000", output)
        self.assertIn("user admin, password grafana_password", output)

    def test_local_monitoring_takes_another_grafana_sign_in(self):
        values, output = self.run_setup("dev", [*self.MONITORING_ONLY, "ops", "Fresh.pass-1"])
        self.assertEqual(values["GRAFANA_ADMIN_USER"], "ops")
        self.assertEqual(values["GRAFANA_ADMIN_PASSWORD"], "Fresh.pass-1")
        self.assertIn("user ops, password Fresh.pass-1", output)

    def test_grafana_sign_in_refuses_what_env_or_compose_would_break(self):
        answers = [*self.MONITORING_ONLY, "an admin", "ops", "short", "with$dollar", "Fresh.pass-1"]
        values, output = self.run_setup("dev", answers)
        self.assertEqual(values["GRAFANA_ADMIN_USER"], "ops")
        self.assertEqual(values["GRAFANA_ADMIN_PASSWORD"], "Fresh.pass-1")
        self.assertIn("Use 1 to 64 letters", output)
        self.assertIn("Use 8 to 128 letters", output)

    def test_local_without_monitoring_asks_no_grafana_sign_in(self):
        values, output = self.run_setup("dev", ["n", "n", "n", "n", "n", "n"])
        self.assertNotIn("monitoring", values["COMPOSE_PROFILES"].split(","))
        self.assertNotIn("Grafana", output)

    def test_production_monitoring_shows_the_generated_grafana_password(self):
        values, output = self.run_setup(
            "prod", ["https://es.example.com", "1", *self.MONITORING_ONLY, "v1", "1", "n", "", ""]
        )
        password = values["GRAFANA_ADMIN_PASSWORD"]
        self.assertRegex(password, r"^[A-Za-z0-9]{32}$")
        self.assertEqual(values["GRAFANA_ADMIN_USER"], "admin")
        self.assertIn(f"user admin, password {password}", output)

    def test_turning_monitoring_on_asks_the_grafana_sign_in(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        values, output = self.run_setup("dev", ["1", "", "", "", "", "", "y", "", "Fresh.pass-1"])
        self.assertIn("monitoring", values["COMPOSE_PROFILES"].split(","))
        self.assertEqual(values["GRAFANA_ADMIN_PASSWORD"], "Fresh.pass-1")
        self.assertIn("user admin, password Fresh.pass-1", output)
        self.assertIn(envtool.GRAFANA_RESET_COMMAND, output)

    def test_turning_monitoring_on_adds_the_grafana_user_an_older_file_lacks(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        self.env_file.write_text(
            re.sub(r"(?m)^GRAFANA_ADMIN_USER=.*\n", "", text), encoding="utf-8"
        )
        values, _ = self.run_setup("dev", ["1", "", "", "", "", "", "y", "", ""])
        self.assertEqual(values["GRAFANA_ADMIN_USER"], "admin")

    def test_monitoring_that_stays_on_asks_no_grafana_sign_in(self):
        self.run_setup("dev", [*self.MONITORING_ONLY, "", ""])
        # No answer is left for a sign-in question: asking one would end the input.
        values, output = self.run_setup("dev", ["1", "", "", "", "", "", ""])
        self.assertIn("monitoring", values["COMPOSE_PROFILES"].split(","))
        self.assertNotIn("Grafana admin user", output)

    def production_file_from_an_earlier_release(self, base_domain: str) -> None:
        """A production file of a release that named the plugin hosts by PLUGINS_BASE_DOMAIN."""
        self.run_setup(
            "prod", ["https://es.example.com", "1", "n", "n", "n", "n", "n", "n", "v1", "1", "n"]
        )
        text = self.env_file.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^PLUGINS_HOST_TEMPLATE=.*$", f"PLUGINS_BASE_DOMAIN={base_domain}", text)
        self.env_file.write_text(text, encoding="utf-8")

    def test_turning_plugins_on_keeps_the_hosts_of_an_earlier_plugins_base_domain(self):
        self.production_file_from_an_earlier_release("plugins.example.com")
        values, _ = self.run_setup("prod", ["1", "n", "n", "n", "y", "n", "n"])
        self.assertEqual(values["PLUGINS_ENABLED"], "true")
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "{id}.plugins.example.com")

    def test_turning_plugins_on_asks_for_a_template_when_the_old_one_is_not_valid(self):
        self.production_file_from_an_earlier_release("plugins.invalid")
        values, output = self.run_setup(
            "prod", ["1", "n", "n", "n", "y", "n", "n", "app-{id}.example.com"]
        )
        self.assertIn("Enter for {id}-app.example.com", output)
        self.assertEqual(values["PLUGINS_HOST_TEMPLATE"], "app-{id}.example.com")

    def test_add_missing_settings_in_production_generates_secrets(self):
        self.env_file.write_text("IMAGE_TAG=v1\n", encoding="utf-8")
        values, _ = self.run_setup("prod", ["3"])
        self.assertEqual(values["IMAGE_TAG"], "v1")
        self.assertRegex(values["DB_PASSWORD"], r"^[A-Za-z0-9]{32,}$")

    def test_start_over_in_production_drops_dev_values_and_keeps_real_ones(self):
        self.env_file.write_text(
            "DB_PASSWORD=root_password\nREDIS_PASSWORD=keepme123\nCHAT_DB_USER=chat\n",
            encoding="utf-8",
        )
        values, output = self.run_setup(
            "prod",
            [
                "4",
                "n",
                "y",
                "https://es.example.com",
                "2",
                "n",
                "n",
                "n",
                "n",
                "n",
                "n",
                "v1",
                "1",
                "n",
            ],
        )
        self.assertEqual(values["REDIS_PASSWORD"], "keepme123")
        self.assertEqual(values["CHAT_DB_USER"], "chat")
        self.assertNotIn(values["DB_PASSWORD"], ("root_password", ""))
        self.assertRegex(values["DJANGO_API_KEY"], r"^[A-Za-z0-9]{32,}$")
        self.assertIn("DB_PASSWORD", output)

    def test_start_over_drops_a_quoted_dev_value(self):
        self.env_file.write_text('DB_PASSWORD="root_password"  # dev\n', encoding="utf-8")
        values, output = self.run_setup(
            "prod",
            [
                "4",
                "n",
                "y",
                "https://es.example.com",
                "2",
                "n",
                "n",
                "n",
                "n",
                "n",
                "n",
                "v1",
                "1",
                "n",
            ],
        )
        self.assertNotIn("root_password", values["DB_PASSWORD"])
        self.assertIn("DB_PASSWORD", output)

    def test_change_features_reads_a_quoted_flag_with_a_comment(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        self.env_file.write_text(
            text.replace("\nCHAT_ENABLED=true\n", '\nCHAT_ENABLED="true" # on\n'), encoding="utf-8"
        )
        _, output = self.run_setup("dev", ["1", "", "", "", "", "", ""])
        self.assertNotIn("out of sync", output)
        self.assertNotIn("docker compose stop", output)

    def dev_file_with(self, **flags: str) -> None:
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        text = self.env_file.read_text(encoding="utf-8")
        for name, value in flags.items():
            text = text.replace(f"\n{name}=True\n", f"\n{name}={value}\n")
        self.env_file.write_text(text, encoding="utf-8")

    def test_auditor_services_stop_only_when_both_audit_switches_off(self):
        self.dev_file_with()
        # Conversations kept; the session switch goes off while the user switch stays on.
        _, output = self.run_setup("dev", ["1", "", "n", "", "", "", ""])
        self.assertNotIn("stop auditor", output)
        self.assertIn(
            "auditor", envtool.read_env_values(self.env_file.read_text())["COMPOSE_PROFILES"]
        )
        # Now the user switch goes off too.
        _, output = self.run_setup("dev", ["1", "", "", "n", "", "", ""])
        self.assertEqual(output.count("docker compose stop auditor opensearch"), 1)
        self.assertNotIn(
            "auditor", envtool.read_env_values(self.env_file.read_text())["COMPOSE_PROFILES"]
        )

    def test_out_of_sync_check_with_two_flags_on_one_profile(self):
        # One flag on keeps the shared profile legitimately on.
        self.dev_file_with(SESSION_AUDIT_TRAIL_ENABLED="false")
        _, output = self.run_setup("dev", ["1", "", "", "", "", "", ""])
        self.assertNotIn("out of sync", output)
        # Both flags off but the profile still on is a real mismatch.
        self.dev_file_with(SESSION_AUDIT_TRAIL_ENABLED="false", USER_AUDIT_TRAIL_ENABLED="false")
        _, output = self.run_setup("dev", ["1", "", "", "", "", "", ""])
        self.assertIn("out of sync", output)

    def test_start_over_keeps_a_private_backup_of_the_old_file(self):
        original = "DB_PASSWORD=keepme123\nDB_NAME=custom_db\n"
        self.env_file.write_text(original, encoding="utf-8")
        self.run_setup(
            "prod",
            ["4", "y", "https://es.example.com", "2", "n", "n", "n", "n", "n", "n", "v1", "1", "n"],
        )
        backup = self.env_file.with_name(".env.backup.env")
        self.assertEqual(backup.read_text(encoding="utf-8"), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_start_over_in_production_rotates_keys_and_drops_historically_published_values(self):
        self.env_file.write_text(
            "DJANGO_API_KEY=epicstaff_realtime_api_key\nAUDIT_JWT_SECRET=keepme123\n"
            "REDIS_PASSWORD=redis_password\nMANAGER_DB_PASSWORD=manager_db_password\n"
            "DB_PASSWORD=keepme456\n",
            encoding="utf-8",
        )
        values, output = self.run_setup(
            "prod",
            [
                "4",
                "n",
                "y",
                "https://es.example.com",
                "2",
                "n",
                "n",
                "n",
                "n",
                "n",
                "n",
                "v1",
                "1",
                "n",
            ],
        )
        self.assertNotEqual(values["DJANGO_API_KEY"], "epicstaff_realtime_api_key")
        self.assertNotEqual(values["AUDIT_JWT_SECRET"], "keepme123")
        self.assertNotEqual(values["REDIS_PASSWORD"], "redis_password")
        self.assertNotEqual(values["MANAGER_DB_PASSWORD"], "manager_db_password")
        self.assertEqual(values["DB_PASSWORD"], "keepme456")
        self.assertIn("REDIS_PASSWORD", output)

    def test_start_over_declined_leaves_the_file_alone(self):
        original = "DB_PASSWORD=root_password\n"
        self.env_file.write_text(original, encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_setup("prod", ["4", "n", "n"])
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), original)

    def test_first_setup_writes_fitted_memory_and_the_note(self):
        self.cpu_count.return_value = 16
        values, output = self.run_setup("prod", DECLINE_ADVANCED_ANSWERS)
        self.assertEqual(values["DJANGO_MEMORY"], "3584m")
        self.assertEqual(values["CHAT_MEMORY"], "1536m")
        self.assertEqual(values["CREW_MEMORY"], "2048m")
        self.assertIn("Memory limits:", output)
        self.assertIn("(64 GB detected)", output)

    def test_first_setup_steps_the_size_down_until_memory_fits(self):
        self.cpu_count.return_value = 4
        self.memory_mb.return_value = 6144
        values, output = self.run_setup("prod", NO_FEATURES_DECLINE_ADVANCED_ANSWERS)
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "1")
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")
        self.assertIn("using the Small server size", output)
        self.assertNotIn("Memory limits do not fit", output)
        self.env_file.unlink()
        self.memory_mb.return_value = 8192
        values, output = self.run_setup("prod", NO_FEATURES_DECLINE_ADVANCED_ANSWERS)
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "3")
        self.assertEqual(values["DJANGO_MEMORY"], "2048m")
        self.assertNotIn("Memory limits do not fit", output)

    def test_first_setup_too_small_asks_and_no_asks_features_again(self):
        self.memory_mb.return_value = 6144
        values, output = self.run_setup(
            "prod",
            [
                "https://es.example.com", "1", "y", "y", "y", "y", "n", "n", "{id}-app.example.com", "v1",
                "1", "n",
                "",  # Continue anyway? Enter takes the default No.
                "n", "n", "n", "n", "n", "n", "n",  # features again, all off; advanced declined
            ],
        )  # fmt: skip
        self.assertIn("Memory limits do not fit", output)
        self.assertIn("ES_PLUGINS_MEMORY", output)
        self.assertEqual(values["CHAT_ENABLED"], "false")
        self.assertEqual(values["PLUGINS_ENABLED"], "false")
        self.assertEqual(values["COMPOSE_PROFILES"], "none")
        self.assertNotIn("PLUGINS_HOST_TEMPLATE={id}-app.example.com", self.env_file.read_text())
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")
        final_screen = output.split("EpicStaff setup")[-1]
        self.assertIn("Memory limits:", final_screen)
        self.assertNotIn("ES_PLUGINS_MEMORY", final_screen)

    def test_first_setup_too_small_and_continued_keeps_the_features(self):
        self.memory_mb.return_value = 4096
        answers = ["https://es.example.com", "1", "y", "y", "n", "n", "n", "n", "v1", "1", "n", "y"]
        values, output = self.run_setup("prod", answers)
        self.assertEqual(values["COMPOSE_PROFILES"], "chat,auditor")
        self.assertIn("OPENSEARCH_MEMORY", output)
        self.assertEqual(values["OPENSEARCH_MEMORY"], "1536m")
        self.assertEqual(values["CREW_MEMORY"], "384m")

    def test_first_setup_keeps_defaults_when_ram_is_unknown(self):
        self.memory_mb.return_value = None
        values, output = self.run_setup("prod", DECLINE_ADVANCED_ANSWERS)
        self.assertEqual(values["CREW_MEMORY"], "2g")
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")  # still follows the Small size
        self.assertIn("Could not detect the memory", output)

    def test_first_setup_advanced_fits_at_the_chosen_size_without_asking(self):
        self.memory_mb.return_value = 8192
        answers = [*NO_FEATURES_ADVANCED_ANSWERS, "1", "2", "2"]
        values, output = self.run_setup("prod", answers)
        self.assertNotIn("Memory limits of the containers?", output)
        self.assertIn("Memory limits:", output.split("EpicStaff setup")[-1])
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")
        self.assertEqual(values["CREW_MEMORY"], "832m")

    def test_first_setup_advanced_size_too_big_warns(self):
        self.memory_mb.return_value = 6144
        # Large on 6 GiB: No re-asks the features and the size question.
        answers = [*NO_FEATURES_ADVANCED_ANSWERS, "3", "2", "2", "n"]
        answers += ["n", "n", "n", "n", "n", "n", "y", "1", "2", "2"]
        values, output = self.run_setup("prod", answers)
        self.assertIn("Memory limits do not fit", output)
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "1")

    def prod_file_with(self, **values: str) -> None:
        envtool.main(["--env-file", str(self.env_file)])
        envtool.rewrite_env_values(self.env_file, values)

    def test_tune_size_change_rewrites_worker_memory_even_when_memory_is_kept(self):
        self.prod_file_with(DJANGO_SGI_WORKERS="6", DJANGO_MEMORY="4g", CHAT_ENABLED="true",
                            COMPOSE_PROFILES="chat", CHAT_WORKERS="4", CHAT_MEMORY="1536m")  # fmt: skip
        # Tune: Small, keep code time, keep logging, keep memory.
        values, _ = self.run_setup("prod", ["2", "2", "1", "1", "2"])
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")
        self.assertEqual(values["CHAT_MEMORY"], "768m")
        self.assertEqual(values["CREW_MEMORY"], "2g")

    def test_tune_fit_rewrites_only_memory_lines(self):
        self.memory_mb.return_value = 16384
        self.prod_file_with(DJANGO_SGI_WORKERS="6")
        original = set(self.env_file.read_text(encoding="utf-8").splitlines())
        _, output = self.run_setup("prod", ["2", "1", "1", "1", ""])
        changed = set(self.env_file.read_text(encoding="utf-8").splitlines()) - original
        self.assertIn("CREW_MEMORY=1664m", changed)
        self.assertEqual(
            {line.split("=")[0] for line in changed if not line.split("=")[0].endswith("_MEMORY")},
            set(),
        )
        self.assertIn("Memory limits:", output)

    def test_change_features_refits_and_warns_when_it_no_longer_fits(self):
        self.memory_mb.return_value = 8192
        self.prod_file_with(DJANGO_SGI_WORKERS="1", CHAT_WORKERS="1")
        # Chat and both audit trails on, No to Continue anyway, then chat alone.
        answers = ["1", "y", "y", "y", "n", "n", "n", "", "y", "n", "n", "n", "n", "n"]
        values, output = self.run_setup("prod", answers)
        self.assertIn("Memory limits do not fit", output)
        self.assertEqual(values["SESSION_AUDIT_TRAIL_ENABLED"], "false")
        self.assertEqual(values["COMPOSE_PROFILES"], "chat")
        self.assertEqual(values["CHAT_MEMORY"], "768m")
        self.assertEqual(values["DJANGO_MEMORY"], "1024m")
        self.assertEqual(values["CREW_MEMORY"], "576m")
        self.assertIn("Memory limits:", output.split("EpicStaff setup")[-1])

    def test_change_features_fits_the_chat_and_auditor_services_it_turns_on(self):
        self.memory_mb.return_value = 16384
        self.prod_file_with(DJANGO_SGI_WORKERS="1", CHAT_WORKERS="2")
        values, output = self.run_setup("prod", ["1", "y", "y", "n", "n", "n", "n"])
        self.assertNotIn("Memory limits do not fit", output)
        self.assertEqual(values["COMPOSE_PROFILES"], "chat,auditor")
        self.assertEqual(values["CHAT_MEMORY"], "1024m")
        self.assertEqual(values["OPENSEARCH_MEMORY"], "1536m")

    def test_tune_too_small_and_declined_asks_again_and_writes_only_the_new_answers(self):
        self.memory_mb.return_value = 6144
        # Tune: Large, five minutes, keep logging, fit memory, No; then Small and keep the rest.
        declined = ["2", "4", "2", "1", "", ""]
        for memory_answer, crew_memory in (("2", "1g"), ("", "384m")):
            with self.subTest(memory=memory_answer or "fit"):
                self.prod_file_with(DJANGO_SGI_WORKERS="3", DJANGO_MEMORY="2560m", CREW_MEMORY="1g")
                values, output = self.run_setup("prod", [*declined, "2", "1", "1", memory_answer])
                self.assertIn("Memory limits do not fit", output)
                self.assertEqual(values["DJANGO_SGI_WORKERS"], "1")
                self.assertEqual(values["DJANGO_MEMORY"], "1024m")
                self.assertEqual(values["SANDBOX_MAX_EXECUTION_TIMEOUT"], "30m")
                self.assertEqual(values["CREW_MEMORY"], crew_memory)
                self.assertNotIn("Memory limits do not fit", output.split("EpicStaff setup")[-1])

    def test_tune_too_small_and_continued_writes_the_chosen_size(self):
        self.memory_mb.return_value = 6144
        self.prod_file_with(DJANGO_SGI_WORKERS="1", DJANGO_MEMORY="1536m")
        values, output = self.run_setup("prod", ["2", "4", "1", "1", "", "y"])
        self.assertIn("Memory limits do not fit", output)
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "6")
        self.assertEqual(values["DJANGO_MEMORY"], "3584m")

    def test_change_features_that_change_nothing_keep_hand_edited_memory(self):
        self.memory_mb.return_value = 4096  # too small: a refit would warn
        self.prod_file_with(CREW_MEMORY="1234m")
        values, output = self.run_setup("prod", ["1", "", "", "", "", "", ""])
        self.assertEqual(values["CREW_MEMORY"], "1234m")
        self.assertNotIn("Memory limits", output)

    def test_change_features_on_dev_does_not_fit(self):
        self.memory_mb.return_value = 1024
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        original = set(self.env_file.read_text(encoding="utf-8").splitlines())
        _, output = self.run_setup("dev", ["1", "y", "y", "y", "", "", ""])
        changed = set(self.env_file.read_text(encoding="utf-8").splitlines()) - original
        self.assertNotIn("Memory limits do not fit", output)
        self.assertNotIn("Memory", output)
        self.assertEqual([line for line in changed if "_MEMORY=" in line], [])

    def test_dev_setup_writes_dev_defaults_and_asks_nothing_new(self):
        self.memory_mb.return_value = 1024
        values, output = self.run_setup("dev", ["n", "y", "y", "", "n", "n"])
        defaults = envtool.target_defaults(self.schema, "dev")
        for name in ("DJANGO_MEMORY", "CREW_MEMORY", "OPENSEARCH_MEMORY"):
            self.assertEqual(values[name], str(defaults[name]), name)
        self.assertNotIn("Memory", output)

    # Voice is on only when REALTIME_ENABLED is true and the realtime profile runs its
    # service, so every way envtool writes the file sets the two together.
    def test_dev_file_turns_voice_on_with_its_profile(self):
        envtool.main(["--dev", "--env-file", str(self.env_file)])
        values = envtool.read_env_values(self.env_file.read_text(encoding="utf-8"))
        self.assertEqual(values.get("REALTIME_ENABLED"), "true")
        self.assertIn("realtime", envtool.parse_profiles(values["COMPOSE_PROFILES"]))

    def test_production_defaults_leave_voice_off_without_its_profile(self):
        defaults = envtool.target_defaults(self.schema, "prod")
        self.assertEqual(defaults.get("REALTIME_ENABLED"), "false")
        self.assertNotIn("realtime", envtool.parse_profiles(str(defaults["COMPOSE_PROFILES"])))

    def test_wizard_writes_the_voice_flag_and_its_profile_together(self):
        def answer_only_voice(voice_answer):
            def answer(prompt):
                if not prompt.startswith("Enable "):
                    raise AssertionError(f"unexpected question: {prompt}")
                return voice_answer if prompt.startswith("Enable voice?") else "n"

            return answer

        for voice_answer, flag, has_profile in (("y", "true", True), ("n", "false", False)):
            with self.subTest(voice=voice_answer):
                self.env_file.unlink(missing_ok=True)
                values, _ = self.run_setup("dev", answer_only_voice(voice_answer))
                self.assertEqual(values.get("REALTIME_ENABLED"), flag)
                self.assertEqual(
                    "realtime" in envtool.parse_profiles(values["COMPOSE_PROFILES"]), has_profile
                )

    def test_interrupt_writes_nothing(self):
        with self.assertRaises(SystemExit):
            self.run_setup("prod", ["https://es.example.com", EOFError()])
        self.assertFalse(self.env_file.exists())


class FakeTerminal(io.StringIO):
    def isatty(self):
        return True


ANSI_CODE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


ALL_ON = {
    "CHAT_ENABLED": True,
    "SESSION_AUDIT_TRAIL_ENABLED": True,
    "USER_AUDIT_TRAIL_ENABLED": True,
    "PLUGINS_ENABLED": True,
    "REALTIME_ENABLED": True,
    "monitoring": True,
}

# Most crewdb connections held outside django_app's web servers:
#   realtime       15 per REALTIME_SGI_WORKERS, 1 by default (SQLAlchemy's default pool, 5 + 10)
#   knowledge_new  15 (SQLAlchemy's default pool)
#   manager        10 (src/manager/db/config.py: pool_size 5 + max_overflow 5)
#   sandbox_new    10 (asyncpg's default pool, min = max = 10)
#   django_jobs    16 (eight background commands, each at a pool of at most 2 set in
#                  docker-compose.yaml)
OTHER_CREWDB_CONNECTIONS = 15 + 15 + 10 + 10 + 16
# Postgres keeps superuser_reserved_connections (3 by default) of max_connections.
POSTGRES_RESERVED_CONNECTIONS = 3


def crewdb_usable_connections() -> int:
    compose = yaml.safe_load((envtool.BASE_DIR / "docker-compose.yaml").read_text(encoding="utf-8"))
    for argument in compose["services"]["crewdb"]["command"]:
        if argument.startswith("max_connections="):
            return int(argument.removeprefix("max_connections=")) - POSTGRES_RESERVED_CONNECTIONS
    raise AssertionError("crewdb's command sets no max_connections: Postgres allows only 100")


class AdvancedSettingsTest(unittest.TestCase):
    def test_large_size_runs_django_as_in_the_schema_defaults(self):
        defaults = envtool.target_defaults(real_schema(), "prod")
        for name in ("DJANGO_SGI_WORKERS", "DJANGO_DB_POOL_MAX_SIZE"):
            self.assertEqual(envtool.SERVER_SIZE_VALUES["large"][name], str(defaults[name]), name)

    def test_every_size_and_the_defaults_fit_the_postgres_connection_budget(self):
        # chatdb is a separate Postgres with the default max_connections of 100: 6 chat workers.
        usable = crewdb_usable_connections()
        sizes = dict(envtool.SERVER_SIZE_VALUES)
        for target in ("prod", "dev"):
            defaults = envtool.target_defaults(real_schema(), target)
            self.assertEqual(str(defaults["REALTIME_SGI_WORKERS"]), "1", target)
            sizes[f"{target} defaults"] = defaults
        for size, values in sizes.items():
            web_servers = int(values["DJANGO_SGI_WORKERS"]) * int(values["DJANGO_DB_POOL_MAX_SIZE"])
            self.assertLessEqual(web_servers + OTHER_CREWDB_CONNECTIONS, usable, size)
            self.assertLessEqual(int(values["CHAT_WORKERS"]), 6, size)

    def test_code_time_limits_keep_crew_waiting_longer_than_sandbox(self):
        for limit in envtool.CODE_TIME_LIMITS:
            values = envtool.advanced_values("small", limit, None, ALL_ON, real_schema())
            sandbox = to_time(values["SANDBOX_MAX_EXECUTION_TIMEOUT"])
            self.assertGreater(to_time(values["CREW_CODE_RESULT_TIMEOUT"]), sandbox, limit)
            self.assertGreaterEqual(sandbox, to_time("5m"), limit)

    def test_schema_defaults_keep_crew_waiting_longer_than_sandbox(self):
        for target in ("prod", "dev"):
            defaults = envtool.target_defaults(real_schema(), target)
            self.assertGreater(
                to_time(str(defaults["CREW_CODE_RESULT_TIMEOUT"])),
                to_time(str(defaults["SANDBOX_MAX_EXECUTION_TIMEOUT"])),
                target,
            )

    def test_verbose_logging_sets_every_service_log_level(self):
        values = envtool.advanced_values("small", "30m", "DEBUG", ALL_ON, real_schema())
        levels = {name: value for name, value in values.items() if name.endswith("_LOG_LEVEL")}
        self.assertEqual(len(levels), 10)
        self.assertEqual(set(levels.values()), {"DEBUG"})

    def test_settings_of_disabled_features_are_left_alone(self):
        all_off = {
            "CHAT_ENABLED": False,
            "SESSION_AUDIT_TRAIL_ENABLED": False,
            "USER_AUDIT_TRAIL_ENABLED": False,
            "PLUGINS_ENABLED": False,
            "REALTIME_ENABLED": False,
            "monitoring": False,
        }
        values = envtool.advanced_values("large", "30m", "DEBUG", all_off, real_schema())
        for name in ("CHAT_WORKERS", "CHAT_LOG_LEVEL", "AUDITOR_LOG_LEVEL", "REALTIME_LOG_LEVEL"):
            self.assertNotIn(name, values)
        self.assertEqual(values["DJANGO_SGI_WORKERS"], "6")
        self.assertEqual(values["DJANGO_LOG_LEVEL"], "DEBUG")
        values = envtool.advanced_values("large", "30m", "DEBUG", ALL_ON, real_schema())
        self.assertEqual(values["CHAT_WORKERS"], "4")
        self.assertEqual(values["AUDITOR_LOG_LEVEL"], "DEBUG")
        self.assertEqual(values["REALTIME_LOG_LEVEL"], "DEBUG")

    def test_offered_log_levels_are_accepted_by_every_service(self):
        # Django accepts stdlib names plus BENCH (settings/logging.py); auditor and webhook hand
        # the level to uvicorn; the rest validate with Env.LOG_LEVELS.
        django = {"CRITICAL", "ERROR", "WARNING", "INFO", "BENCH", "DEBUG"}
        uvicorn = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "TRACE"}
        accepted = django & uvicorn & set(envtool.Env.LOG_LEVELS)
        self.assertEqual({level.upper() for level in envtool.LOG_CHOICES}, accepted)

    def test_cpu_count_falls_back_to_every_cpu_when_the_affinity_mask_is_refused(self):
        with (
            mock.patch.object(envtool.os, "sched_getaffinity", side_effect=OSError, create=True),
            mock.patch.object(envtool.os, "cpu_count", return_value=5),
        ):
            self.assertEqual(envtool.detect_cpu_count(), 5)

    def test_server_size_follows_the_cpu_bands_of_the_labels(self):
        expected = {
            None: "small", 0: "small", 1: "small", 3: "small", 4: "medium", 7: "medium", 8: "large"
        }  # fmt: skip
        for cpu_count, size in expected.items():
            self.assertEqual(envtool.server_size_for(cpu_count), size, cpu_count)

    def test_nothing_chosen_changes_nothing(self):
        self.assertEqual(envtool.advanced_values(None, None, None, ALL_ON, real_schema()), {})


class TerminalOutputTest(unittest.TestCase):
    def run_setup(self, answers: list, environment: dict[str, str], output: io.StringIO) -> str:
        env_file = Path(tempfile.mkdtemp()) / ".env"
        with (
            mock.patch.dict(os.environ, {"TERM": "xterm-256color", **environment}),
            mock.patch("builtins.input", side_effect=answers),
            contextlib.redirect_stdout(output),
        ):
            if "NO_COLOR" not in environment:
                os.environ.pop("NO_COLOR", None)
            envtool.run_setup(real_schema(), "dev", env_file)
        return output.getvalue()

    def test_terminal_clears_the_screen_per_question_and_shows_the_answers_so_far(self):
        output = self.run_setup(["n", "y", "y", "y", "", ""], {}, FakeTerminal())
        self.assertEqual(output.count("\x1b[2J"), 7)
        self.assertIn("\x1b[32m", output)
        final_screen = ANSI_CODE.sub("", output.split("\x1b[2J\x1b[H")[-1])
        self.assertIn("EpicStaff setup", final_screen)
        self.assertIn("✓ Conversations: no", final_screen)
        self.assertIn("✓ Session audit trail: yes", final_screen)
        self.assertIn("✓ Wrote", final_screen)

    def test_no_color_keeps_clearing_but_drops_colours(self):
        output = self.run_setup(["n", "y", "y", "y", "", ""], {"NO_COLOR": "1"}, FakeTerminal())
        self.assertIn("\x1b[2J", output)
        self.assertEqual(
            ANSI_CODE.sub("", output.replace("\x1b[2J\x1b[H", "")),
            output.replace("\x1b[2J\x1b[H", ""),
        )

    def test_output_that_is_not_a_terminal_has_no_escape_codes(self):
        output = self.run_setup(["n", "y", "y", "y", "", ""], {}, io.StringIO())
        self.assertNotIn("\x1b", output)
        self.assertIn("✓ Conversations: no", output)


class MainTest(unittest.TestCase):
    def test_setup_without_a_tty_exits_with_a_hint(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=False),
            self.assertRaises(SystemExit) as raised,
        ):
            envtool.main(["--setup", "--env-file", str(env_file)])
        self.assertIn("docker run -it", str(raised.exception.code))
        self.assertFalse(env_file.exists())

    def test_setup_with_update_is_a_usage_error(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
            envtool.main(["--setup", "--update"])
        self.assertEqual(raised.exception.code, 2)
        self.assertRegex(
            errors.getvalue(), r"--(setup|update): not allowed with argument --(update|setup)"
        )

    def test_update_of_a_missing_file_tells_to_generate_it_first(self):
        missing = Path(tempfile.mkdtemp()) / ".env"
        with self.assertRaises(SystemExit) as raised:
            envtool.main(["--update", "--dev", "--env-file", str(missing)])
        self.assertIn("without --update", str(raised.exception.code))
        self.assertFalse(missing.exists())

    def test_update_prints_the_tune_hint_when_memory_variables_were_added(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        schema_file = env_file.with_name("env.yaml")
        schema_file.write_text(
            "groups:\n  crew:\n    vars:\n      CREW_PORT:\n        default: 8000\n"
            "      CREW_MEMORY:\n        default: 2g\n",
            encoding="utf-8",
        )
        arguments = ["--update", "--env-file", str(env_file), "--schema-file", str(schema_file)]
        env_file.write_text("CREW_PORT=1\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            envtool.main(arguments)
        self.assertIn('pick "Tune performance and limits"', output.getvalue())
        self.assertIn("envtool.py --setup", output.getvalue())
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            envtool.main(arguments)  # nothing added the second time
        self.assertNotIn("Tune performance and limits", output.getvalue())

    def test_update_prints_the_summary(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        env_file.write_text("CREW_PORT=1\n", encoding="utf-8")
        schema_file = env_file.with_name("env.yaml")
        schema_file.write_text(
            "groups:\n  crew:\n    vars:\n      CREW_PORT:\n        default: 8000\n"
            "      CREW_HOST:\n        default: crew\n",
            encoding="utf-8",
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            envtool.main(
                ["--update", "--env-file", str(env_file), "--schema-file", str(schema_file)]
            )
        self.assertIn("added 1: CREW_HOST", output.getvalue())
        self.assertTrue(env_file.read_text(encoding="utf-8").endswith("\nCREW_HOST=crew\n"))


class MemoryFitTests(unittest.TestCase):
    def test_reserve_is_one_gib_or_ten_percent(self):
        self.assertEqual(envtool.memory_reserve_mb(4096), 1024)
        self.assertEqual(envtool.memory_reserve_mb(65536), 6553)

    def test_worker_memory_follows_the_worker_counts(self):
        self.assertEqual(
            envtool.worker_memory_values({"DJANGO_SGI_WORKERS": "6", "CHAT_WORKERS": "2"}),
            {"DJANGO_MEMORY": "3584m", "CHAT_MEMORY": "1024m"},
        )

    def test_a_big_host_keeps_every_default(self):
        fit = envtool.fit_memory_limits(65536, [], {"DJANGO_SGI_WORKERS": "6"})
        self.assertTrue(fit.fits)
        self.assertEqual(fit.values["CREW_MEMORY"], "2048m")
        self.assertEqual(fit.values["DJANGO_MEMORY"], "3584m")
        self.assertNotIn("OPENSEARCH_MEMORY", fit.values)  # auditor profile off

    def test_a_small_host_scales_down_but_never_below_a_floor(self):
        fit = envtool.fit_memory_limits(8192, [], {"DJANGO_SGI_WORKERS": "1"})
        self.assertTrue(fit.fits)
        self.assertLessEqual(fit.total_mb, 8192 - 1024)
        for limit in envtool.MEMORY_LIMITS:
            if limit.profile is None:
                self.assertGreaterEqual(int(fit.values[limit.variable][:-1]), limit.floor_mb)
            self.assertEqual(int(fit.values.get(limit.variable, "0m")[:-1]) % 64, 0)

    def test_storage_counts_its_metrics_room_only_with_the_monitoring_profile(self):
        def fixed_mb(profiles):
            # The fixed part of the total: what the scaled limits leave of it.
            fit = envtool.fit_memory_limits(16384, profiles, {"DJANGO_SGI_WORKERS": "1"})
            scaled = sum(
                int(fit.values[limit.variable][:-1])
                for limit in envtool.MEMORY_LIMITS
                if limit.profile is None
            )
            return fit.total_mb - scaled

        monitoring_fixed = sum(
            memory
            for service, (memory, _, profile) in envtool.FIXED_LIMITS.items()
            if profile == "monitoring"
        )
        storage_room = envtool.FIXED_LIMITS["storage"][0] - envtool.STORAGE_WITHOUT_METRICS_MB
        self.assertEqual(fixed_mb(["monitoring"]) - fixed_mb([]), monitoring_fixed + storage_room)

    def test_a_6gb_host_fits_at_small_size(self):
        # 6144 - 1024 reserve - 704 fixed - 1024 Django = 3392 left; floors need 3328.
        # realtime's fixed 256m counts only with its profile, off here.
        fit = envtool.fit_memory_limits(6144, [], {"DJANGO_SGI_WORKERS": "1"})
        self.assertTrue(fit.fits)
        self.assertLessEqual(fit.total_mb, 6144 - 1024)
        scaled = sum(
            int(fit.values[limit.variable][:-1])
            for limit in envtool.MEMORY_LIMITS
            if limit.profile is None
        )
        self.assertEqual(fit.total_mb - scaled, 704 + 1024)  # one-shot containers not counted

    def test_too_small_when_the_floors_do_not_fit(self):
        # 6 GiB at Medium: 3 Django workers leave 2368 for floors that need 3328.
        fit = envtool.fit_memory_limits(6144, [], {"DJANGO_SGI_WORKERS": "3"})
        self.assertFalse(fit.fits)
        self.assertEqual(fit.largest[0], "DJANGO_MEMORY")

    def test_plugins_memory_counts_but_is_never_written(self):
        small = envtool.fit_memory_limits(
            32768, ["plugins"], {"DJANGO_SGI_WORKERS": "1", "ES_PLUGINS_MEMORY": "4g"}
        )
        big = envtool.fit_memory_limits(
            32768, ["plugins"], {"DJANGO_SGI_WORKERS": "1", "ES_PLUGINS_MEMORY": "6144m"}
        )
        self.assertNotIn("ES_PLUGINS_MEMORY", small.values)
        self.assertEqual(big.total_mb - small.total_mb, 2048)

    def test_plugins_db_memory_is_fitted_only_with_the_plugins_profile(self):
        values = {"DJANGO_SGI_WORKERS": "1", "ES_PLUGINS_MEMORY": "4g"}
        self.assertNotIn("PLUGINS_DB_MEMORY", envtool.fit_memory_limits(65536, [], values).values)
        big = envtool.fit_memory_limits(65536, ["plugins"], values)
        self.assertEqual(big.values["PLUGINS_DB_MEMORY"], "2048m")
        small = envtool.fit_memory_limits(8192, ["plugins"], values)
        self.assertEqual(small.values["PLUGINS_DB_MEMORY"], "1024m")  # held at its floor

    def test_too_small_names_the_plugin_node_among_the_largest(self):
        fit = envtool.fit_memory_limits(
            4096, ["plugins"], {"DJANGO_SGI_WORKERS": "1", "ES_PLUGINS_MEMORY": "4g"}
        )
        self.assertFalse(fit.fits)
        self.assertEqual(fit.largest[0], "ES_PLUGINS_MEMORY")

    def test_detect_memory_returns_none_when_the_os_cannot_say(self):
        with mock.patch.object(envtool.os, "sysconf", side_effect=ValueError):
            self.assertIsNone(envtool.detect_memory_mb())

    def test_memory_note_reads_in_gigabytes(self):
        fit = envtool.fit_memory_limits(65536, [], {"DJANGO_SGI_WORKERS": "6"})
        self.assertRegex(
            envtool.memory_note(fit),
            r"^Memory limits: \d+\.\d GB for containers, 6\.4 GB kept free for the system \(64 GB detected\)\.$",
        )


def humanize_mb(value) -> int:
    text = str(value).strip().lower()
    if text[-1] in "kmg":  # Docker writes 2g / 128m; humanize wants gb / mb
        text += "b"
    return envtool.humanize.to_byte_size(text) // 2**20


class ComposeLimitTests(unittest.TestCase):
    def setUp(self):
        self.compose = yaml.safe_load((envtool.BASE_DIR / "docker-compose.yaml").read_text())[
            "services"
        ]
        self.defaults = envtool.target_defaults(real_schema(), "prod")

    def test_every_service_has_a_memory_and_a_process_limit(self):
        for name, service in self.compose.items():
            self.assertIn("mem_limit", service, name)
            self.assertIn("pids_limit", service, name)

    def test_sized_services_read_their_variable(self):
        for limit in envtool.MEMORY_LIMITS:
            for service in limit.services:
                self.assertEqual(self.compose[service]["mem_limit"], f"${{{limit.variable}:?}}")
            self.assertEqual(
                humanize_mb(self.defaults[limit.variable]), limit.default_mb, limit.variable
            )

    def test_fixed_services_match_the_table(self):
        for service, (memory_mb, pids, _) in envtool.FIXED_LIMITS.items():
            self.assertEqual(humanize_mb(self.compose[service]["mem_limit"]), memory_mb, service)
            self.assertEqual(self.compose[service]["pids_limit"], pids, service)

    def test_every_compose_service_is_accounted_for_with_its_profile(self):
        profile_of = {}
        for limit in envtool.MEMORY_LIMITS:
            profile_of.update(dict.fromkeys(limit.services, limit.profile))
        profile_of["django_app"] = envtool.WORKER_MEMORY["DJANGO_MEMORY"][3]
        profile_of["chat"] = envtool.WORKER_MEMORY["CHAT_MEMORY"][3]
        profile_of["es_plugins"] = "plugins"
        profile_of.update({service: row[2] for service, row in envtool.FIXED_LIMITS.items()})
        self.assertEqual(set(self.compose), set(profile_of))
        for service, profile in profile_of.items():
            profiles = self.compose[service].get("profiles")
            self.assertEqual(profiles, None if profile is None else [profile], service)

    def test_sized_services_have_their_process_and_cpu_limits(self):
        pids = {
            "crewdb": 512,
            "plugins_db": 512,
            "opensearch": 4096,
            "sandbox_worker": "${SANDBOX_WORKER_PIDS:?}",
        }
        sized = {
            service: limit.variable.removesuffix("_MEMORY")
            for limit in envtool.MEMORY_LIMITS
            for service in limit.services
        }
        sized |= {"django_app": "DJANGO", "chat": "CHAT"}
        for service, prefix in sized.items():
            self.assertEqual(self.compose[service]["pids_limit"], pids.get(service, 1024), service)
            self.assertEqual(self.compose[service]["cpus"], f"${{{prefix}_CPUS:?}}", service)

    def test_cpu_variables_default_to_no_cap(self):
        for name, value in self.defaults.items():
            if name.endswith("_CPUS") and name != "ES_PLUGINS_CPUS":
                self.assertEqual(str(value), "0", name)

    def test_large_size_django_memory_matches_the_schema_default(self):
        self.assertEqual(
            envtool.worker_memory_values(envtool.SERVER_SIZE_VALUES["large"])["DJANGO_MEMORY"],
            f"{humanize_mb(self.defaults['DJANGO_MEMORY'])}m",
        )


class SizeWorkerMemoryFromTest(unittest.TestCase):
    ENV_TEXT = (
        "DJANGO_SGI_WORKERS=1\nDJANGO_MEMORY=1024m  # sized for one worker\n"
        "CHAT_WORKERS=1\nCHAT_MEMORY=768m\nCREW_MEMORY=2g\n"
    )

    def size(self, override_text: str) -> str:
        directory = Path(tempfile.mkdtemp())
        env_file, override_file = directory / ".env", directory / "deploy.env"
        env_file.write_text(self.ENV_TEXT, encoding="utf-8")
        override_file.write_text(override_text, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            envtool.main(
                ["--env-file", str(env_file), "--size-worker-memory-from", str(override_file)]
            )
        return env_file.read_text(encoding="utf-8")

    def test_override_worker_count_sizes_the_env_file_memory(self):
        text = self.size("DJANGO_SGI_WORKERS=6\nCHAT_WORKERS=3\n")
        self.assertEqual(
            text,
            "DJANGO_SGI_WORKERS=1\nDJANGO_MEMORY=3584m  # sized for one worker\n"
            "CHAT_WORKERS=1\nCHAT_MEMORY=1280m\nCREW_MEMORY=2g\n",
        )

    def test_memory_the_override_sets_itself_is_left_alone(self):
        text = self.size("DJANGO_SGI_WORKERS=6\nDJANGO_MEMORY=5g\nCHAT_MEMORY=1g\n")
        self.assertEqual(text, self.ENV_TEXT)

    def test_without_worker_counts_in_the_override_the_env_file_counts_apply(self):
        self.ENV_TEXT = self.ENV_TEXT.replace("DJANGO_SGI_WORKERS=1", "DJANGO_SGI_WORKERS=2")
        text = self.size("INSTANCE_PREFIX=dev_\n")
        self.assertIn("DJANGO_MEMORY=1536m  # sized for one worker\n", text)
        self.assertIn("CHAT_MEMORY=768m\n", text)

    def test_a_missing_override_file_exits_and_changes_nothing(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        env_file.write_text(self.ENV_TEXT, encoding="utf-8")
        with self.assertRaises(SystemExit) as raised:
            envtool.main(
                ["--env-file", str(env_file), "--size-worker-memory-from", str(env_file) + ".x"]
            )
        self.assertIn("does not exist", str(raised.exception.code))
        self.assertEqual(env_file.read_text(encoding="utf-8"), self.ENV_TEXT)


if __name__ == "__main__":
    unittest.main()
