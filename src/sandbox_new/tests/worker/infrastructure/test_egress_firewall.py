"""Coverage for the worker's egress firewall: the iptables-restore input apply() installs
-- with the internet open or blocked --, the resolv.conf parsing behind its DNS
carve-out, and how apply() reports failure.

Everything goes through apply(), the worker's interface to the firewall, so the rule
builders it shares with the manager's build sandbox can move or gain parameters without
these tests changing. The rules are pinned byte for byte: the worker's policy must stay
exactly what it was.

No real iptables: `subprocess.run` and `socket.getaddrinfo` are faked so the
tests run unprivileged on any host.
"""

import socket
import subprocess
from pathlib import Path

import pytest

from worker.infrastructure.isolation import egress_firewall
from worker.infrastructure.isolation.egress_firewall import (
    EgressCarveOuts,
    EgressFirewallUnavailableError,
)


CATCH_ALL_REJECT = "-A SANDBOX_EGRESS -j REJECT --reject-with icmp-admin-prohibited"

FULL_IPV4_RULESET = (
    "*filter\n"
    ":SANDBOX_EGRESS - [0:0]\n"
    "-A OUTPUT -m owner --uid-owner 1000 -j SANDBOX_EGRESS\n"
    "-A SANDBOX_EGRESS -o lo -j ACCEPT\n"
    "-A SANDBOX_EGRESS -d 10.89.0.1/32 -p udp --dport 53 -j ACCEPT\n"
    "-A SANDBOX_EGRESS -d 10.89.0.1/32 -p tcp --dport 53 -j ACCEPT\n"
    "-A SANDBOX_EGRESS -d 172.20.0.5/32 -p tcp --dport 9000 -j ACCEPT\n"
    "-A SANDBOX_EGRESS -d 0.0.0.0/8 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 10.0.0.0/8 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 100.64.0.0/10 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 169.254.0.0/16 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 172.16.0.0/12 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 192.0.0.0/24 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 192.168.0.0/16 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 198.18.0.0/15 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 224.0.0.0/4 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 240.0.0.0/4 -j REJECT --reject-with icmp-admin-prohibited\n"
    "-A SANDBOX_EGRESS -d 168.63.129.16/32 -j REJECT --reject-with icmp-admin-prohibited\n"
    "COMMIT\n"
)

IPV6_RULESET = (
    "*filter\n"
    "-A OUTPUT -m owner --uid-owner 1000 ! -o lo -j REJECT "
    "--reject-with icmp6-adm-prohibited\nCOMMIT\n"
)


@pytest.fixture(autouse=True)
def firewall_not_applied(monkeypatch):
    monkeypatch.setattr(egress_firewall, "_active_carve_outs", None)


class _FakeRestore:
    """Stands in for subprocess.run, recording each restore command and its input."""

    def __init__(self, failing_command: str | None = None, error: Exception | None = None):
        self.calls: list[tuple[str, str]] = []
        self._failing_command = failing_command
        self._error = error

    def __call__(self, argv, *, input, check, capture_output, text):
        assert check and capture_output and text
        self.calls.append((argv[0], input))
        if argv[0] == self._failing_command:
            raise self._error
        return subprocess.CompletedProcess(argv, 0, "", "")

    def ruleset(self, command: str) -> str:
        return next(rules for name, rules in self.calls if name == command)


def _install_fake_restore(monkeypatch, fake: _FakeRestore) -> _FakeRestore:
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


class _FirewallHost:
    """The worker's surroundings apply() reads: resolv.conf, IPv6 and the storage DNS."""

    def __init__(self, monkeypatch, tmp_path: Path):
        self._monkeypatch = monkeypatch
        self.resolv_conf = tmp_path / "resolv.conf"
        self.if_inet6 = tmp_path / "if_inet6"
        self.resolv_conf.write_text("nameserver 10.89.0.1\n")
        self.if_inet6.write_text("")
        monkeypatch.setattr(egress_firewall, "RESOLV_CONF_PATH", self.resolv_conf)
        monkeypatch.setattr(egress_firewall, "_IF_INET6_PATH", self.if_inet6)
        monkeypatch.setattr(egress_firewall.settings, "STORAGE_HOST", "storage")
        monkeypatch.setattr(egress_firewall.settings, "STORAGE_PORT", 9000)
        self.resolve_storage_to("172.20.0.5")

    def resolve_storage_to(self, *addresses: str) -> None:
        def _fake_getaddrinfo(host, port, family, type):
            assert (host, port, family, type) == (
                "storage",
                9000,
                socket.AF_INET,
                socket.SOCK_STREAM,
            )
            # Each address twice, as getaddrinfo can answer once per socket type.
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 9000))
                for address in addresses
                for _ in range(2)
            ]

        self._monkeypatch.setattr(egress_firewall.socket, "getaddrinfo", _fake_getaddrinfo)


@pytest.fixture
def firewall_host(monkeypatch, tmp_path) -> _FirewallHost:
    return _FirewallHost(monkeypatch, tmp_path)


class TestInstalledIpv4Rules:
    def test_full_ruleset(self, monkeypatch, firewall_host):
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert fake.ruleset("iptables-restore") == FULL_IPV4_RULESET

    @pytest.mark.parametrize("block_internet", [False, True])
    def test_every_accept_precedes_every_reject(self, monkeypatch, firewall_host, block_internet):
        firewall_host.resolv_conf.write_text("nameserver 10.89.0.1\nnameserver 192.168.1.1\n")
        firewall_host.resolve_storage_to("172.20.0.5", "10.0.0.7")
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=block_internet)

        lines = fake.ruleset("iptables-restore").splitlines()
        accept_indexes = [index for index, line in enumerate(lines) if line.endswith("ACCEPT")]
        reject_indexes = [index for index, line in enumerate(lines) if "-j REJECT" in line]
        assert len(accept_indexes) == 7
        assert max(accept_indexes) < min(reject_indexes)

    @pytest.mark.parametrize("block_internet", [False, True])
    def test_loopback_is_not_blocked(self, monkeypatch, firewall_host, block_internet):
        """Docker's DNS on 127.0.0.11 is DNATed to a random port, so only a loopback
        ACCEPT ahead of every REJECT keeps name resolution working."""
        firewall_host.resolv_conf.write_text("nameserver 127.0.0.11\n")
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=block_internet)

        lines = fake.ruleset("iptables-restore").splitlines()
        assert "127.0.0.0/8" not in "\n".join(lines)
        first_reject = min(index for index, line in enumerate(lines) if "-j REJECT" in line)
        assert lines.index("-A SANDBOX_EGRESS -o lo -j ACCEPT") < first_reject

    def test_blocking_the_internet_ends_the_chain_with_a_reject_of_everything_else(
        self, monkeypatch, firewall_host
    ):
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=True)

        lines = fake.ruleset("iptables-restore").splitlines()
        assert lines[-2:] == [CATCH_ALL_REJECT, "COMMIT"]
        assert lines.count(CATCH_ALL_REJECT) == 1

    def test_an_open_internet_has_no_reject_of_everything_else(self, monkeypatch, firewall_host):
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert CATCH_ALL_REJECT not in fake.ruleset("iptables-restore").splitlines()


def test_the_ipv6_ruleset_rejects_all_non_loopback_traffic_of_uid(monkeypatch, firewall_host):
    fake = _install_fake_restore(monkeypatch, _FakeRestore())

    egress_firewall.apply(1000, block_internet=False)

    assert fake.ruleset("ip6tables-restore") == IPV6_RULESET


class TestDnsCarveOutFromResolvConf:
    def test_keeps_only_ipv4_nameserver_lines(self, monkeypatch, firewall_host):
        firewall_host.resolv_conf.write_text(
            "# Generated by Docker\n"
            "# nameserver 8.8.8.8\n"
            "search example.internal\n"
            "nameserver 127.0.0.11\n"
            "nameserver   10.89.0.1   \n"
            "nameserver fe80::1%eth0\n"
            "nameserver ::1\n"
            "nameserver not-an-ip\n"
            "nameserver\n"
            "options ndots:0\n"
        )
        _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert egress_firewall.active_carve_outs().nameservers == ("127.0.0.11", "10.89.0.1")

    def test_missing_file_yields_no_nameservers(self, monkeypatch, firewall_host):
        firewall_host.resolv_conf.unlink()
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert egress_firewall.active_carve_outs().nameservers == ()
        assert "--dport 53" not in fake.ruleset("iptables-restore")


class TestApply:
    def test_installs_both_rulesets_and_marks_active(self, monkeypatch, firewall_host):
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert fake.calls == [
            ("iptables-restore", FULL_IPV4_RULESET),
            ("ip6tables-restore", IPV6_RULESET),
        ]
        assert egress_firewall.is_active()
        assert egress_firewall.active_carve_outs() == EgressCarveOuts(
            nameservers=("10.89.0.1",), storage_endpoints=(("172.20.0.5", 9000),)
        )

    @pytest.mark.parametrize("block_internet", [False, True])
    def test_the_installed_ruleset_blocks_the_internet_only_when_asked(
        self, monkeypatch, firewall_host, block_internet
    ):
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=block_internet)

        ipv4_rules = fake.ruleset("iptables-restore").splitlines()
        assert (CATCH_ALL_REJECT in ipv4_rules) is block_internet

    def test_skips_ip6tables_without_ipv6_in_the_netns(self, monkeypatch, firewall_host):
        firewall_host.if_inet6.unlink()
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert [command for command, _ in fake.calls] == ["iptables-restore"]
        assert egress_firewall.is_active()

    def test_unresolvable_storage_host_drops_only_the_storage_carve_out(
        self, monkeypatch, firewall_host
    ):
        def _unresolvable(*args, **kwargs):
            raise socket.gaierror("Name or service not known")

        monkeypatch.setattr(egress_firewall.socket, "getaddrinfo", _unresolvable)
        fake = _install_fake_restore(monkeypatch, _FakeRestore())

        egress_firewall.apply(1000, block_internet=False)

        assert "--dport 9000" not in fake.ruleset("iptables-restore")
        assert egress_firewall.active_carve_outs().storage_endpoints == ()

    def test_missing_binary_raises_and_stays_inactive(self, monkeypatch, firewall_host):
        _install_fake_restore(
            monkeypatch,
            _FakeRestore(
                "iptables-restore", FileNotFoundError(2, "No such file", "iptables-restore")
            ),
        )

        with pytest.raises(EgressFirewallUnavailableError, match="iptables-restore could not be run"):
            egress_firewall.apply(1000, block_internet=False)

        assert not egress_firewall.is_active()

    def test_restore_failure_raises_with_stderr_and_stays_inactive(
        self, monkeypatch, firewall_host
    ):
        # ip6tables fails after iptables succeeded: a half-installed firewall
        # must not count as active.
        error = subprocess.CalledProcessError(
            2,
            ["ip6tables-restore"],
            stderr="ip6tables-restore: Permission denied (you must be root)\n",
        )
        _install_fake_restore(monkeypatch, _FakeRestore("ip6tables-restore", error))

        with pytest.raises(EgressFirewallUnavailableError) as raised:
            egress_firewall.apply(1000, block_internet=False)

        assert "ip6tables-restore exited with 2" in str(raised.value)
        assert "Permission denied (you must be root)" in str(raised.value)
        assert not egress_firewall.is_active()
