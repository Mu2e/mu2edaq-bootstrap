"""Stream R-FIX: one home-domain implementation for deploy and the report (INTERFACES 17.1 OD-9,
D-6).

The report keyed domains on (home server, inode, FULL home path), used a home-id marker only
without an inode and ranked primaries mgr mc2 mc1-gateway gateway mc1-worker ...; deploy keys on
a valid marker unified with fs:<owner>:<inode>:<home basename>, never merges two valid markers and
ranks in the INTERFACES 13 class order. The report now runs deploy's build_domains, so it shows the
domains deploy will act on.
"""

from mu2edaq_bootstrap import domains
from mu2edaq_bootstrap.report.aggregate import compute_domains
from mu2edaq_bootstrap.report.model import HostInfo, Target

UUID = "0f1e2d3c-4b5a-4968-8776-655443322110"


def _target(fqdn, cls, home, inode, source="/dev/sda3", fstype="xfs", home_id=None, version="v1.0.0"):
    t = Target(host=HostInfo(fqdn=fqdn, short=fqdn.split(".")[0], host_class=cls), account="mu2eshift")
    t.status = {"home": home, "home_stat": {"exists": True, "inode": inode, "fs_source": source, "fs_type": fstype},
                "home_id": home_id or {"present": False}, "installed": True, "version": version,
                "release_id": version + "-20261209T000000Z"}
    return t


def test_an_export_mounted_at_another_path_is_one_domain():
    server = _target("mu2e-mgr-01.fnal.gov", "mgr", "/data/home/mu2eshift", 1342177401)
    client = _target("mu2e-trk-01.fnal.gov", "mc2", "/home/mu2eshift", 1342177401,
                     source="mu2e-mgr-01.fnal.gov:/data/home", fstype="nfs4")
    (rec,) = compute_domains([server, client])
    assert rec["members"] == ["mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov"], rec
    assert rec["primary"] == "mu2e-mgr-01.fnal.gov" and rec["kind"] == "nfs"
    assert server.domain == client.domain == rec["id"]


def test_the_primary_follows_the_interfaces_13_class_order():
    gw = _target("g2gateway01.fnal.gov", "mc1-gateway", "/home/mu2eshift", 77, source="fs01:/export", fstype="nfs4")
    worker = _target("mu2e-mc1-worker-05.fnal.gov", "mc1-worker", "/home/mu2eshift", 77, source="fs01:/export",
                     fstype="nfs4")
    (rec,) = compute_domains([gw, worker])
    assert rec["primary"] == "mu2e-mc1-worker-05.fnal.gov"
    want = sorted(["g2gateway01.fnal.gov", "mu2e-mc1-worker-05.fnal.gov"],
                  key=lambda h: domains.class_rank({"g2gateway01.fnal.gov": "mc1-gateway"}.get(h, "mc1-worker")))
    assert want[0] == rec["primary"]


def test_two_valid_markers_are_never_merged():
    a = _target("mu2e-mc1-worker-05.fnal.gov", "mc1-worker", "/home/mu2eshift", 5,
                home_id={"present": True, "valid": True, "uuid": UUID, "path": "/home/mu2eshift", "inode": 5})
    b = _target("mu2e-mc1-worker-16.fnal.gov", "mc1-worker", "/home/mu2eshift", 5,
                home_id={"present": True, "valid": True, "uuid": UUID.replace("0f1e", "aaaa"),
                         "path": "/home/mu2eshift", "inode": 5})
    recs = compute_domains([a, b])
    assert len(recs) == 2 and {r["kind"] for r in recs} == {"marker"}


def test_report_and_deploy_agree_on_the_domains():
    targets = [
        _target("mu2e-mgr-01.fnal.gov", "mgr", "/data/home/mu2eshift", 9),
        _target("mu2e-trk-01.fnal.gov", "mc2", "/home/mu2eshift", 9, source="mu2e-mgr-01.fnal.gov:/data/home",
                fstype="nfs4"),
        _target("mu2e-mc1-worker-05.fnal.gov", "mc1-worker", "/home/mu2eshift", 9),
    ]
    recs = compute_domains(targets)
    views = [domains.HomeView(host=t.host.fqdn, host_class=t.host.host_class, account=t.account,
                              home=t.status["home"], inode=t.status["home_stat"]["inode"],
                              fs_source=t.status["home_stat"]["fs_source"], fs_type=t.status["home_stat"]["fs_type"])
             for t in targets]
    deploy = domains.build_domains(views)
    assert sorted(tuple(r["members"]) for r in recs) == sorted(tuple(sorted(d.members)) for d in deploy)
    assert sorted(r["primary"] for r in recs) == sorted(d.primary for d in deploy)
