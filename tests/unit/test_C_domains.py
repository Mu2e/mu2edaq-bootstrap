"""H-08 (unit): home-domain keys, grouping, primary selection, copied markers, marker conflicts and splits."""

import random

import pytest

from mu2edaq_bootstrap.domains import (CLASS_RANK, HomeView, build_domains, class_rank, fs_key, marker_key,
                                       nfs_server)

MGR, TRK, DCS = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-dcs-01.fnal.gov"
W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
NFS = dict(fs_source="mu2e-mgr-01.fnal.gov:/home", fs_type="nfs4", fs_target="/home")
LOCAL = dict(fs_source="/dev/mapper/almalinux-home", fs_type="xfs", fs_target="/home")


def view(host, cls, account="mu2etrk", home="/home/mu2etrk", inode=1342177408, home_id=None, **fs):
    spec = dict(LOCAL)
    spec.update(fs)
    return HomeView(host=host, host_class=cls, account=account, home=home, inode=inode, home_id=home_id, **spec)


def test_nfs_server_parsing():
    assert nfs_server("mu2e-mgr-01.fnal.gov:/home", "nfs4") == "mu2e-mgr-01.fnal.gov"
    assert nfs_server("MU2E-MGR-01:/home", "nfs") == "mu2e-mgr-01"
    assert nfs_server("[fd00::1]:/export/home", "nfs4") == "fd00::1"
    assert nfs_server("10.226.1.10:/home", None) == "10.226.1.10"
    assert nfs_server("/dev/mapper/almalinux-home", "xfs") is None
    assert nfs_server("host:/x", "xfs") is None  # a host:/path SOURCE on a local filesystem type is not NFS
    assert nfs_server(None, "nfs4") is None


def test_fs_key_server_and_clients_coincide():
    server = view(MGR, "mgr")
    client = view(TRK, "mc2", **NFS)
    assert fs_key(server) == fs_key(client) == "fs:mu2e-mgr-01.fnal.gov:1342177408:mu2etrk"
    # the client may mount the export under another path: the last component and the inode still match
    moved = view(DCS, "mc2", home="/nfs/home/mu2etrk", fs_source="mu2e-mgr-01.fnal.gov:/home", fs_type="nfs4",
                 fs_target="/nfs/home")
    assert fs_key(moved) == fs_key(server)
    assert fs_key(view(MGR, "mgr", inode=None)) is None


def test_nfs_server_and_clients_form_one_domain_with_the_server_primary():
    domains = build_domains([view(TRK, "mc2", **NFS), view(DCS, "mc2", **NFS), view(MGR, "mgr")])
    assert len(domains) == 1
    domain = domains[0]
    assert domain.kind == "nfs" and domain.server == MGR
    assert domain.primary == MGR
    assert domain.members == [MGR, DCS, TRK]  # server first, then class rank, then alphabetical
    assert domain.id == "mu2etrk:fs:mu2e-mgr-01.fnal.gov:1342177408:mu2etrk"


def test_short_server_names_are_resolved_to_the_inventory_fqdn():
    names = {"mu2e-mgr-01": MGR}
    domains = build_domains([view(MGR, "mgr"), view(TRK, "mc2", fs_source="mu2e-mgr-01:/home", fs_type="nfs4")],
                            resolve=lambda n: names.get(n, n))
    assert len(domains) == 1 and domains[0].server == MGR


def test_without_the_server_the_best_class_then_alphabetical_order_is_primary():
    domains = build_domains([view(TRK, "mc2", **NFS), view(DCS, "mc2", **NFS),
                             view("mu2e-mc1-cr-01.fnal.gov", "mc1-console", **NFS)])
    assert len(domains) == 1
    assert domains[0].server == MGR and domains[0].primary == DCS  # server not a member: mc2 before console, d < t
    assert domains[0].members == [DCS, TRK, "mu2e-mc1-cr-01.fnal.gov"]


def test_local_homes_on_different_hosts_are_separate_domains():
    domains = build_domains([view(W05, "mc1-worker", account="mu2etem", home="/home/mu2etem"),
                             view(W16, "mc1-worker", account="mu2etem", home="/home/mu2etem")])
    assert [d.members for d in domains] == [[W05], [W16]]
    assert all(d.kind == "local" for d in domains)


def test_domains_are_per_account():
    domains = build_domains([view(MGR, "mgr", account="mu2etrk"), view(MGR, "mgr", account="mu2edcs",
                                                                       home="/home/mu2edcs", inode=7)])
    assert sorted(d.account for d in domains) == ["mu2edcs", "mu2etrk"]


def home_id(uuid="0b6ad7f6-3c55-4d0a-9e43-2f7b1c9d8e01", path="/home/mu2etrk", inode="1342177408"):
    return {"uuid": uuid, "host": MGR, "path": path, "inode": inode, "created": "2026-12-08T15:04:05Z"}


def test_a_valid_marker_is_the_key_and_unifies_with_fs_keys():
    marked = view(MGR, "mgr", home_id=home_id())
    assert marker_key(marked) == ("marker:0b6ad7f6-3c55-4d0a-9e43-2f7b1c9d8e01", None)
    domains = build_domains([marked, view(TRK, "mc2", **NFS)])
    assert len(domains) == 1
    assert domains[0].kind == "marker" and domains[0].id == "mu2etrk:marker:0b6ad7f6-3c55-4d0a-9e43-2f7b1c9d8e01"
    assert domains[0].members == [MGR, TRK]


@pytest.mark.parametrize("hid", [home_id(inode="99"), home_id(path="/home/other"), home_id(uuid="x;rm -rf")])
def test_a_copied_or_malformed_marker_is_flagged_and_not_used(hid):
    copied = view(W16, "mc1-worker", account="mu2etem", home="/home/mu2etrk", home_id=hid)
    key, flag = marker_key(copied)
    assert key is None and flag == "copied-marker@%s" % W16
    domains = build_domains([copied])
    assert domains[0].kind == "local" and domains[0].id.startswith("mu2etem:fs:")
    assert domains[0].flags == ["copied-marker@%s" % W16]


def test_two_valid_markers_are_never_merged_by_a_colliding_fs_key():
    a = view(MGR, "mgr", home_id=home_id(uuid="aaaaaaaa-0000-0000-0000-000000000001"))
    b = view(TRK, "mc2", home_id=home_id(uuid="bbbbbbbb-0000-0000-0000-000000000002"), **NFS)
    domains = build_domains([a, b])
    assert len(domains) == 2
    assert any("marker-conflict@" in flag for d in domains for flag in d.flags)


def test_views_without_an_inode_get_no_domain():
    assert build_domains([view(MGR, "mgr", inode=None)]) == []


def test_result_is_independent_of_the_input_order():
    views = [view(TRK, "mc2", **NFS), view(DCS, "mc2", **NFS), view(MGR, "mgr"),
             view(W05, "mc1-worker", account="mu2etem", home="/home/mu2etem"),
             view(W16, "mc1-worker", account="mu2etem", home="/home/mu2etem")]
    expected = [d.to_json() for d in build_domains(views)]
    for seed in range(5):
        shuffled = list(views)
        random.Random(seed).shuffle(shuffled)
        assert [d.to_json() for d in build_domains(shuffled)] == expected


def test_split_moves_a_member_into_its_own_domain():
    domain = build_domains([view(MGR, "mgr"), view(TRK, "mc2", **NFS), view(DCS, "mc2", **NFS)])[0]
    alone = domain.split(TRK)
    assert TRK not in domain.members and domain.members == [MGR, DCS]
    assert alone.members == [TRK] and alone.parent == domain.id and alone.primary == TRK
    assert alone.flags == ["split-from:%s" % domain.id]
    with pytest.raises(ValueError):
        domain.split(TRK)


def test_class_rank_follows_interfaces_13():
    assert CLASS_RANK[0] == "mgr" and CLASS_RANK[1] == "mc2"
    assert class_rank("mgr") < class_rank("mc2") < class_rank("teststand") < class_rank("unknown-class")
