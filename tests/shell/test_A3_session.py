"""Stream A3: runtime/libexec/mu2edaq-session, the Kerberos/identity/Vault critical section.

Every row of the INTERFACES 10 decision table (with the D22 defaults KRB_PURGE_SHARED=always,
KRB_GROUP_KINIT=login and the D23 binding IDENTITY_BIND=tty) runs three ways: the sh code
eval'ed by bash and by dash, the csh code eval'ed by tcsh. Each run checks the consumer's
environment afterwards, the caches on disk (below SHIM_KRB5_ROOT) and the shim call log, plus
the invariants that hold for every run: the output is eval-only code, nothing ever runs
kdestroy -A or ssh-add, only shared or delegated caches are destroyed, the group kinit is
always a keytab kinit, ~/.vault-token is never written and nothing lands in the real /tmp.
Also: tty binding, nested-shell idempotence, the Vault SPNEGO login through a fake curl,
timeouts (SHIM_*_SLEEP), and the command line.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

G2 = "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV"       # principal of the fallback keytab
CR = "mu2e-controlroom/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
KCM_SUB = "KCM:%s:abc" % h.UID
SSH_CONN = "10.226.1.5 50000 10.226.1.10 22"
KR = "KEYRING:persistent:" + h.UID                    # EL10 default_ccache_name (1.7 (krb collections))
KR_ENV = {"SSH_CONNECTION": SSH_CONN, "SHIM_KRB5_DEFAULT_CC": KR}


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    return h.make_rt(tmp_path_factory.mktemp("a3rt"))


class Row:
    """One situation of the decision table and what must happen in it."""

    def __init__(self, rid, env=None, caches=None, login=True, keytabs=None, new_cache=True,
                 kinit=None, destroyed=(), kept=(), person=False, vault=False, notes=(),
                 no_krb_calls=False, unset=(), keep_env=(), kinit_fails=False, vault_cc=h.DELEGATED):
        self.id = rid
        self.env = env or {}
        self.caches = caches or {}
        self.login = login
        # keytabs: {file name in ~/.krb5: [principals]}; None = the account's own keytab
        self.keytabs = {h.ACCOUNT + ".keytab": [h.GROUP_P]} if keytabs is None else keytabs
        self.new_cache = new_cache
        self.kinit = kinit           # None: no kinit; else (keytab file name, principal)
        self.kinit_fails = kinit_fails
        self.vault_cc = vault_cc     # KRB5CCNAME of the Vault login (None: unset)
        self.destroyed = destroyed   # cache names that must be kdestroyed ("" = the default)
        self.kept = kept             # cache names whose files must survive
        self.person = person
        self.vault = vault
        self.notes = notes           # regexes, each must match a mu2edaq-session note
        self.no_krb_calls = no_krb_calls
        self.unset = unset           # variables of the input env that must be gone
        self.keep_env = keep_env     # variables of the input env that must stay unchanged


OWN_KINIT = (h.ACCOUNT + ".keytab", h.GROUP_P)
PERSON_ENV = {"MU2EDAQ_PERSON": "someone", "MU2EDAQ_PERSON_SRC": "mu2e-identity",
              "GIT_AUTHOR_NAME": "Someone", "GIT_AUTHOR_EMAIL": "someone@example.org",
              "GIT_COMMITTER_NAME": "Someone", "GIT_COMMITTER_EMAIL": "someone@example.org",
              "GIT_SSH_COMMAND": "ssh -i /nowhere/id_someone -o IdentitiesOnly=yes"}
VAULT_ENV = {"VAULT_TOKEN": "s.oldtoken", "BAO_TOKEN": "s.oldtoken"}
SAME_TTY_OURS = {"KRB5CCNAME": h.OURS, "MU2EDAQ_KRB_CC": h.OURS, "MU2EDAQ_KRB_TTY": h.TTY}

# sshd's real per-login cache on EL9/EL10 (OpenSSH's 10-X template; glibc's mkstemp fills the last 6), as seen on
# mu2e-mc1-cr-04 on 2026-12-10, where 1.0-1.7 classed it "other": no person, and the person's TGT was not destroyed.
DELEGATED_SSHD = "FILE:/tmp/krb5cc_%s_XXXX43y1Bv" % h.UID

ROWS = [
    # --- delegated (sshd's FILE:/tmp/krb5cc_<uid>_XXXX<6 random>) holding a person ---------
    Row("delegated-person-login", env={"KRB5CCNAME": h.DELEGATED}, caches={h.DELEGATED: h.PERSON_P},
        login=True, kinit=OWN_KINIT, destroyed=[h.DELEGATED], person=True),
    Row("delegated-person-nonlogin", env={"KRB5CCNAME": h.DELEGATED}, caches={h.DELEGATED: h.PERSON_P},
        login=False, kinit=OWN_KINIT, destroyed=[h.DELEGATED], person=True),
    Row("delegated-person-kinit-never", env={"KRB5CCNAME": h.DELEGATED,
                                             "MU2EDAQ_DOTFILES_KRB_GROUP_KINIT": "never"},
        caches={h.DELEGATED: h.PERSON_P}, login=True, kinit=None, destroyed=[h.DELEGATED], person=True),
    Row("delegated-person-identity-auto-off", env={"KRB5CCNAME": h.DELEGATED,
                                                   "MU2EDAQ_DOTFILES_IDENTITY_AUTO": "off"},
        caches={h.DELEGATED: h.PERSON_P}, login=False, kinit=OWN_KINIT, destroyed=[h.DELEGATED],
        person=False),
    Row("delegated-person-vault", env={"KRB5CCNAME": h.DELEGATED, "MU2EDAQ_DOTFILES_VAULT_LOGIN": "on",
                                       "SHIM_CURL_URL_MAP": "{urlmap}"},
        caches={h.DELEGATED: h.PERSON_P}, login=True, kinit=OWN_KINIT, destroyed=[h.DELEGATED],
        person=True, vault=True),
    Row("delegated-person-vault-down", env={"KRB5CCNAME": h.DELEGATED, "MU2EDAQ_DOTFILES_VAULT_LOGIN": "on"},
        caches={h.DELEGATED: h.PERSON_P}, login=True, kinit=OWN_KINIT, destroyed=[h.DELEGATED],
        person=True, notes=[r"no Vault token: cannot connect to https://vault\.test:8200/v1/auth/kerberos/login$"]),
    # --- delegated without a person (not in the contract table: left to sshd) -------------
    Row("delegated-group-login", env={"KRB5CCNAME": h.DELEGATED}, caches={h.DELEGATED: h.GROUP_P},
        login=True, kinit=OWN_KINIT, kept=[h.DELEGATED]),
    Row("delegated-group-nonlogin", env={"KRB5CCNAME": h.DELEGATED}, caches={h.DELEGATED: h.GROUP_P},
        login=False, kinit=None, kept=[h.DELEGATED]),
    Row("delegated-empty", env={"KRB5CCNAME": h.DELEGATED}, login=True, kinit=OWN_KINIT),
    # --- shared ---------------------------------------------------------------------------
    Row("shared-unset-login", login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("shared-unset-nonlogin", login=False, kinit=None, destroyed=[""]),
    Row("shared-person-purge-always", caches={h.SHARED: h.PERSON_P}, login=False, kinit=None,
        destroyed=[""]),
    Row("shared-person-purge-person", env={"MU2EDAQ_DOTFILES_KRB_PURGE_SHARED": "person"},
        caches={h.SHARED: h.PERSON_P}, login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("shared-person-purge-never", env={"MU2EDAQ_DOTFILES_KRB_PURGE_SHARED": "never"},
        caches={h.SHARED: h.PERSON_P}, login=False, kinit=None, kept=[h.SHARED]),
    Row("shared-group-purge-person", env={"MU2EDAQ_DOTFILES_KRB_PURGE_SHARED": "person"},
        caches={h.SHARED: h.GROUP_P}, login=False, kinit=None, kept=[h.SHARED]),
    Row("shared-group-purge-always", caches={h.SHARED: h.GROUP_P}, login=True, kinit=OWN_KINIT,
        destroyed=[""]),
    Row("shared-explicit-file", env={"KRB5CCNAME": h.SHARED}, caches={h.SHARED: h.PERSON_P},
        login=True, kinit=OWN_KINIT, destroyed=[h.SHARED]),
    Row("shared-kinit-always-nonlogin", env={"MU2EDAQ_DOTFILES_KRB_GROUP_KINIT": "always"},
        login=False, kinit=OWN_KINIT, destroyed=[""]),
    Row("shared-kinit-never-login", env={"MU2EDAQ_DOTFILES_KRB_GROUP_KINIT": "never"},
        login=True, kinit=None, destroyed=[""]),
    Row("shared-kcm", env={"KRB5CCNAME": "KCM:"}, login=True, kinit=OWN_KINIT, destroyed=["KCM:"]),
    Row("shared-kcm-uid", env={"KRB5CCNAME": "KCM:" + h.UID}, login=False, kinit=None,
        destroyed=["KCM:" + h.UID]),
    Row("shared-keyring", env={"KRB5CCNAME": "KEYRING:persistent:" + h.UID}, login=False, kinit=None,
        destroyed=["KEYRING:persistent:" + h.UID]),
    Row("kcm-delegated-ssh", env={"KRB5CCNAME": KCM_SUB, "SSH_CONNECTION": SSH_CONN}, login=True,
        kinit=OWN_KINIT),
    Row("kcm-subsidiary-local", env={"KRB5CCNAME": KCM_SUB}, login=True, new_cache=False),
    # --- same tty: nested shell or re-source ------------------------------------------------
    Row("same-tty-ours", env=dict(SAME_TTY_OURS), caches={h.OURS: h.GROUP_P}, new_cache=False,
        kept=[h.OURS], no_krb_calls=True),
    Row("same-tty-ours-person", env=dict(SAME_TTY_OURS), caches={h.OURS: h.PERSON_P}, new_cache=False,
        kept=[h.OURS], no_krb_calls=True),
    Row("same-tty-delegated", env={"KRB5CCNAME": h.DELEGATED, "MU2EDAQ_KRB_TTY": h.TTY},
        caches={h.DELEGATED: h.PERSON_P}, new_cache=False, kept=[h.DELEGATED], no_krb_calls=True),
    Row("same-tty-other", env={"KRB5CCNAME": "FILE:{tmp}/other_cc", "MU2EDAQ_KRB_TTY": h.TTY},
        caches={"FILE:{tmp}/other_cc": h.PERSON_P}, new_cache=False, kept=["FILE:{tmp}/other_cc"],
        no_krb_calls=True),
    Row("same-tty-but-shared", env={"MU2EDAQ_KRB_TTY": h.TTY}, login=True, kinit=OWN_KINIT,
        destroyed=[""]),
    Row("notty-is-never-the-same-tty", env={"A3_TTY": "notty", "KRB5CCNAME": h.OURS,
                                            "MU2EDAQ_KRB_TTY": "notty"},
        caches={h.OURS: h.PERSON_P}, login=True, kinit=OWN_KINIT, kept=[h.OURS]),
    # --- ours / other inherited from another tty ----------------------------------------------
    Row("ours-other-tty-person", env={"KRB5CCNAME": h.OURS, "MU2EDAQ_KRB_TTY": h.OTHER_TTY},
        caches={h.OURS: h.PERSON_P}, login=True, kinit=OWN_KINIT, kept=[h.OURS]),
    Row("ours-other-tty-person-nonlogin", env={"KRB5CCNAME": h.OURS, "MU2EDAQ_KRB_TTY": h.OTHER_TTY},
        caches={h.OURS: h.PERSON_P}, login=False, kinit=None, kept=[h.OURS]),
    Row("ours-other-tty-person-bind-off", env={"KRB5CCNAME": h.OURS, "MU2EDAQ_KRB_TTY": h.OTHER_TTY,
                                               "MU2EDAQ_DOTFILES_IDENTITY_BIND": "off"},
        caches={h.OURS: h.PERSON_P}, new_cache=False, kept=[h.OURS]),
    Row("ours-other-tty-group", env={"KRB5CCNAME": h.OURS, "MU2EDAQ_KRB_TTY": h.OTHER_TTY},
        caches={h.OURS: h.GROUP_P}, new_cache=False, kept=[h.OURS]),
    Row("other-person", env={"KRB5CCNAME": "FILE:{tmp}/other_cc"}, caches={"FILE:{tmp}/other_cc": h.PERSON_P},
        login=True, kinit=OWN_KINIT, kept=["FILE:{tmp}/other_cc"]),
    Row("other-group", env={"KRB5CCNAME": "FILE:{tmp}/other_cc"}, caches={"FILE:{tmp}/other_cc": h.GROUP_P},
        new_cache=False, kept=["FILE:{tmp}/other_cc"]),
    Row("other-uids-default-cache", env={"KRB5CCNAME": "FILE:/tmp/krb5cc_1000"},
        caches={"FILE:/tmp/krb5cc_1000": h.PERSON_P}, login=True, kinit=OWN_KINIT,
        kept=["FILE:/tmp/krb5cc_1000"]),
    # --- KRB=off -------------------------------------------------------------------------
    Row("krb-off", env={"KRB5CCNAME": h.DELEGATED, "MU2EDAQ_DOTFILES_KRB": "off"},
        caches={h.DELEGATED: h.PERSON_P}, new_cache=False, kept=[h.DELEGATED], no_krb_calls=True),
    # --- the group keytab ------------------------------------------------------------------
    Row("keytab-missing", login=True, keytabs={}, kinit=None, destroyed=[""],
        notes=[r"no group ticket: no keytab .*/\.krb5/mu2eshift\.keytab or .*/\.krb5/mu2edaq\.keytab; "
               r"the private cache is empty$"]),
    Row("fallback-keytab", login=True, keytabs={"mu2edaq.keytab": [G2]}, kinit=("mu2edaq.keytab", G2),
        destroyed=[""]),
    Row("fallback-none", env={"MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB": "none"}, login=True,
        keytabs={"mu2edaq.keytab": [G2]}, kinit=None, destroyed=[""],
        notes=[r"no group ticket: no keytab .*/mu2eshift\.keytab \(fallback disabled\); the private cache is empty$"]),
    Row("fallback-empty-means-default", env={"MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB": ""}, login=True,
        keytabs={"mu2edaq.keytab": [G2]}, kinit=("mu2edaq.keytab", G2), destroyed=[""]),
    Row("principal-override", env={"MU2EDAQ_DOTFILES_KRB_PRINCIPAL": CR}, login=True,
        keytabs={h.ACCOUNT + ".keytab": [h.GROUP_P, CR]}, kinit=(h.ACCOUNT + ".keytab", CR), destroyed=[""]),
    Row("kinit-fails", env={"MU2EDAQ_DOTFILES_KRB_PRINCIPAL": CR}, login=True,
        kinit=(h.ACCOUNT + ".keytab", CR), destroyed=[""], kinit_fails=True,
        notes=[r"group kinit of mu2e-controlroom/mu2edaq/mu2e\.fnal\.gov@FNAL\.GOV failed \(kinit: Keytab "
               r"contains no suitable keys for .*\); the private cache is empty$"]),
    # --- tty binding (D23) ----------------------------------------------------------------------
    Row("bind-person-other-tty", env=dict(SAME_TTY_OURS, MU2EDAQ_PERSON_TTY=h.OTHER_TTY,
                                          MU2EDAQ_IDENTITY_CC=h.OURS, **PERSON_ENV),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        unset=tuple(PERSON_ENV) + ("MU2EDAQ_PERSON_TTY", "MU2EDAQ_IDENTITY_CC")),
    Row("bind-person-same-tty", env=dict(SAME_TTY_OURS, MU2EDAQ_PERSON_TTY=h.TTY, **PERSON_ENV),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        keep_env=tuple(PERSON_ENV) + ("MU2EDAQ_PERSON_TTY",)),
    Row("bind-vault-other-tty", env=dict(SAME_TTY_OURS, MU2EDAQ_VAULT_TTY=h.OTHER_TTY, **VAULT_ENV),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        unset=("VAULT_TOKEN", "BAO_TOKEN", "MU2EDAQ_VAULT_TTY")),
    Row("bind-vault-same-tty", env=dict(SAME_TTY_OURS, MU2EDAQ_VAULT_TTY=h.TTY, **VAULT_ENV),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        keep_env=("VAULT_TOKEN", "BAO_TOKEN", "MU2EDAQ_VAULT_TTY")),
    Row("bind-unmarked-variables-untouched", env=dict(SAME_TTY_OURS, **dict(PERSON_ENV, **VAULT_ENV)),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        keep_env=tuple(PERSON_ENV) + tuple(VAULT_ENV)),
    Row("bind-off", env=dict(SAME_TTY_OURS, MU2EDAQ_DOTFILES_IDENTITY_BIND="off",
                             MU2EDAQ_PERSON_TTY=h.OTHER_TTY, MU2EDAQ_VAULT_TTY=h.OTHER_TTY,
                             **dict(PERSON_ENV, **VAULT_ENV)),
        caches={h.OURS: h.GROUP_P}, new_cache=False, no_krb_calls=True,
        keep_env=tuple(PERSON_ENV) + tuple(VAULT_ENV) + ("MU2EDAQ_PERSON_TTY", "MU2EDAQ_VAULT_TTY")),
    Row("bind-applies-with-krb-off", env={"MU2EDAQ_DOTFILES_KRB": "off", "MU2EDAQ_PERSON_TTY": h.OTHER_TTY,
                                          "MU2EDAQ_VAULT_TTY": h.OTHER_TTY, **dict(PERSON_ENV, **VAULT_ENV)},
        new_cache=False, no_krb_calls=True,
        unset=tuple(PERSON_ENV) + tuple(VAULT_ENV) + ("MU2EDAQ_PERSON_TTY", "MU2EDAQ_VAULT_TTY")),
    Row("capture-replaces-stale-identity", env={"KRB5CCNAME": h.DELEGATED, "MU2EDAQ_PERSON_TTY": h.OTHER_TTY,
                                                "MU2EDAQ_KRB_PREV": h.OURS, **PERSON_ENV},
        caches={h.DELEGATED: h.PERSON_P}, login=True, kinit=OWN_KINIT, destroyed=[h.DELEGATED],
        person=True, unset=("MU2EDAQ_KRB_PREV",)),
    # appended (indices above are used by other tests): sshd's real cache name, 1.7 (krb)
    Row("delegated-sshd-name-person-login", env={"KRB5CCNAME": DELEGATED_SSHD}, caches={DELEGATED_SSHD: h.PERSON_P},
        login=True, kinit=OWN_KINIT, destroyed=[DELEGATED_SSHD], person=True),
    # appended: person capture from a shared KEYRING/KCM collection, 1.7 (krb collections). EL10 hosts
    # set default_ccache_name = KEYRING:persistent:%{uid}: no per-login FILE cache, KRB5CCNAME unset.
    # A cache value is (principal, klist -f flags, age of the ticket in s).
    Row("keyring-forwarded-fresh-person", env=dict(KR_ENV), caches={KR: (h.PERSON_P, "fFRIA", 5)},
        login=True, kinit=OWN_KINIT, destroyed=[""], person=True),
    Row("keyring-forwarded-explicit-ccname", env={"SSH_CONNECTION": SSH_CONN, "KRB5CCNAME": KR},
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[KR], person=True),
    Row("kcm-forwarded-fresh-person", env=dict(KR_ENV, SHIM_KRB5_DEFAULT_CC="KCM:" + h.UID),
        caches={"KCM:" + h.UID: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT,
        destroyed=[""], person=True),
    Row("kcm-bare-forwarded-fresh-person", env={"SSH_CONNECTION": SSH_CONN, "KRB5CCNAME": "KCM:"},
        caches={"KCM:": (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=["KCM:"],
        person=True),
    Row("keyring-forwarded-vault", env=dict(KR_ENV, MU2EDAQ_DOTFILES_VAULT_LOGIN="on", SHIM_CURL_URL_MAP="{urlmap}"),
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""], person=True,
        vault=True, vault_cc=None),
    Row("keyring-forwarded-window-edge", env=dict(KR_ENV), caches={KR: (h.PERSON_P, "fFRIA", 100)},
        login=True, kinit=OWN_KINIT, destroyed=[""], person=True),
    Row("keyring-forwarded-window-knob", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW="900"),
        caches={KR: (h.PERSON_P, "fFRIA", 600)}, login=True, kinit=OWN_KINIT, destroyed=[""], person=True),
    Row("keyring-forwarded-purge-never", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_PURGE_SHARED="never"),
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""], person=True,
        notes=[r"KRB_PURGE_SHARED=never: the forwarded ticket of %s in the shared cache was destroyed anyway$"
               % h.PERSON]),
    Row("keyring-forwarded-purge-person", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_PURGE_SHARED="person"),
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""], person=True),
    Row("keyring-not-forwarded", env=dict(KR_ENV), caches={KR: (h.PERSON_P, "FRIA", 5)},
        login=True, kinit=OWN_KINIT, destroyed=[""]),
    # the age check is opt-in (KRB_COLLECTION_WINDOW > 0; default 0): live mu2e-mc1-worker-17 showed a forwarded
    # TGT 21 min old on a fresh login (the client reuses the start time of its first forward)
    Row("keyring-forwarded-old-start-default", env=dict(KR_ENV), caches={KR: (h.PERSON_P, "fFRIA", 1300)},
        login=True, kinit=OWN_KINIT, destroyed=[""], person=True),
    Row("keyring-stale", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW="120"),
        caches={KR: (h.PERSON_P, "fFRIA", 600)}, login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-ticket-from-the-future", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW="120"),
        caches={KR: (h.PERSON_P, "fFRIA", -300)}, login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-no-ssh-connection", env={"SHIM_KRB5_DEFAULT_CC": KR}, caches={KR: (h.PERSON_P, "fFRIA", 5)},
        login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-non-login-shell", env=dict(KR_ENV), caches={KR: (h.PERSON_P, "fFRIA", 5)},
        login=False, kinit=None, destroyed=[""]),
    Row("keyring-knob-off", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_COLLECTION_PERSON="off"),
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-identity-auto-off", env=dict(KR_ENV, MU2EDAQ_DOTFILES_IDENTITY_AUTO="off"),
        caches={KR: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-group-principal", env=dict(KR_ENV), caches={KR: (h.GROUP_P, "fFRIA", 5)},
        login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-empty", env=dict(KR_ENV), login=True, kinit=OWN_KINIT, destroyed=[""]),
    Row("keyring-purge-never-not-forwarded", env=dict(KR_ENV, MU2EDAQ_DOTFILES_KRB_PURGE_SHARED="never"),
        caches={KR: (h.PERSON_P, "FRIA", 5)}, login=True, kinit=OWN_KINIT, kept=[KR]),
    Row("plain-shared-file-forwarded-is-no-collection",
        env={"SSH_CONNECTION": SSH_CONN, "KRB5CCNAME": h.SHARED}, caches={h.SHARED: (h.PERSON_P, "fFRIA", 5)},
        login=True, kinit=OWN_KINIT, destroyed=[h.SHARED]),
    Row("default-file-forwarded-is-no-collection", env={"SSH_CONNECTION": SSH_CONN},
        caches={h.SHARED: (h.PERSON_P, "fFRIA", 5)}, login=True, kinit=OWN_KINIT, destroyed=[""]),
]


def _subst(value, tmp_path):
    return value.replace("{tmp}", str(tmp_path)).replace("{urlmap}", str(tmp_path / "urlmap"))


def _setup(row, tmp_path, shim_env):
    home = h.make_home(tmp_path, keytab=False)
    for name, principals in row.keytabs.items():
        h.write_keytab(home / ".krb5" / name, principals)
    krb_root = tmp_path / "krb"
    env_in = {k: _subst(v, tmp_path) for k, v in row.env.items()}
    env = h.base_env(tmp_path, home, shim_env["SHIM_LOG"], env_in)
    for cc, spec in row.caches.items():
        principal, flags, age = spec if isinstance(spec, tuple) else (spec, None, 0)
        h.write_cache(krb_root, _subst(cc, tmp_path), principal, flags=flags, age=age)
    answer = tmp_path / "login.json"
    answer.write_text('{"request_id":"r1","auth":{"client_token":"%s","accessor":"a1","policies":["p"]}}\n'
                      % h.TOKEN)
    (tmp_path / "urlmap").write_text("%s/v1/auth/kerberos/login\t%s\t0\n" % (h.VAULT_ADDR, answer))
    return home, krb_root, env, env_in


def _check_invariants(r, mode, shim_log, home, env_in):
    assert r.rc == 0 and r.consumer_rc == 0, r.err
    assert h.code_lines_are_eval_only(r.code, mode), r.code
    assert not [l for l in r.err.splitlines() if not l.startswith("mu2edaq-session: ")], r.err
    ssh_conn = bool(env_in.get("SSH_CONNECTION"))
    for c in h.calls(shim_log, "kdestroy"):
        assert "-A" not in c["argv"], c
        cls = h.cc_class(c["env"]["KRB5CCNAME"], ssh_connection=ssh_conn)
        assert cls in ("shared", "delegated"), "destroyed a %s cache: %r" % (cls, c)
    for c in h.calls(shim_log, "kinit"):
        assert c["argv"][:2] == ["-k", "-t"], c
    assert h.calls(shim_log, "ssh-add") == []
    assert not (home / ".vault-token").exists()
    assert h.tmp_krb5cc_leftovers() == []
    assert h.TOKEN not in r.err
    for c in h.calls(shim_log):
        assert h.TOKEN not in " ".join(c["argv"]), c


@pytest.mark.parametrize("consumer", h.CONSUMERS)
@pytest.mark.parametrize("row", ROWS, ids=[r.id for r in ROWS])
def test_decision_table(row, consumer, rt, tmp_path, shim_env):
    home, krb_root, env, env_in = _setup(row, tmp_path, shim_env)
    log = shim_env["SHIM_LOG"]
    args = ["--csh" if consumer == "tcsh" else "--sh"] + (["--login"] if row.login else [])
    r = h.run_helper(consumer, rt, h.SESSION, args, env, tmp_path / "work")
    mode = "csh" if consumer == "tcsh" else "sh"
    _check_invariants(r, mode, log, home, env_in)
    out = r.env
    calls = h.calls(log)
    krb_calls = [c for c in calls if c["cmd"] in ("klist", "kinit", "kdestroy")]

    # --- the cache the shell ends up with
    cc_in = env_in.get("KRB5CCNAME")
    if row.new_cache:
        new = out.get("KRB5CCNAME", "")
        assert h.OURS_RE.match(new), (new, r.code, r.err)
        assert new != cc_in
        assert out.get("MU2EDAQ_KRB_CC") == new
        assert out.get("MU2EDAQ_KRB_TTY") == env.get("A3_TTY", "notty")
    else:
        assert out.get("KRB5CCNAME") == cc_in, r.code
        assert "KRB5CCNAME" not in r.code
        assert out.get("MU2EDAQ_KRB_CC") == env_in.get("MU2EDAQ_KRB_CC")
        assert out.get("MU2EDAQ_KRB_TTY") == env_in.get("MU2EDAQ_KRB_TTY")
    if row.no_krb_calls:
        assert krb_calls == [], krb_calls

    # --- group kinit
    kinits = h.calls(log, "kinit")
    if row.kinit:
        kt_name, principal = row.kinit
        assert len(kinits) == 1, kinits
        assert kinits[0]["argv"] == ["-k", "-t", str(home / ".krb5" / kt_name), principal]
        assert kinits[0]["env"]["KRB5CCNAME"] == out["KRB5CCNAME"]
        if not row.kinit_fails:
            assert h.read_cache_principal(krb_root, out["KRB5CCNAME"]) == principal
    else:
        assert kinits == []
    if row.new_cache and (not row.kinit or row.kinit_fails):
        assert h.read_cache_principal(krb_root, out["KRB5CCNAME"]) is None, "the private cache must be empty"

    # --- destroyed and kept caches
    kdestroys = h.calls(log, "kdestroy")
    assert [c["env"]["KRB5CCNAME"] for c in kdestroys] == [cc or None for cc in row.destroyed]
    for cc in row.destroyed:
        if cc.startswith("FILE:") or cc == "":
            path = h.cache_path(krb_root, cc or env_in.get("SHIM_KRB5_DEFAULT_CC", h.SHARED))
            assert not path.exists(), path
    for cc in row.kept:
        assert h.cache_path(krb_root, _subst(cc, tmp_path)).exists(), cc

    # --- the person (captured only from a delegated login ticket)
    if row.person:
        assert out.get("MU2EDAQ_PERSON") == h.PERSON
        assert out.get("MU2EDAQ_PERSON_SRC") == "krb5-login"
        assert out.get("MU2EDAQ_PERSON_TTY") == h.TTY
        assert out.get("GIT_AUTHOR_NAME") == out.get("GIT_COMMITTER_NAME") == "Test Persona"
        assert out.get("GIT_AUTHOR_EMAIL") == out.get("GIT_COMMITTER_EMAIL") == h.PERSON + "@example.org"
        assert out.get("GIT_SSH_COMMAND") == "ssh -i %s/.ssh/id_%s_ed25519 -o IdentitiesOnly=yes" % (home, h.PERSON)
        # capture comes before the kdestroy of the cache it was read from
        order = [c["cmd"] for c in krb_calls]
        assert order.index("klist") < order.index("kdestroy")
    elif "MU2EDAQ_PERSON" not in env_in:
        for var in h.PERSON_VARS:
            assert var not in out, var

    # --- Vault SPNEGO login: with the person's ticket, before the kdestroy, token in env only
    curls = h.calls(log, "curl")
    if row.vault:
        assert out.get("VAULT_TOKEN") == out.get("BAO_TOKEN") == h.TOKEN
        assert out.get("MU2EDAQ_VAULT_TTY") == h.TTY
        assert len(curls) == 1
        assert curls[0]["env"]["KRB5CCNAME"] == row.vault_cc
        assert curls[0]["argv"][:1] == ["-q"] and "--negotiate" in curls[0]["argv"]
        assert curls[0]["argv"][-1] == h.VAULT_ADDR + "/v1/auth/kerberos/login"
        seq = [c["cmd"] for c in calls]
        assert seq.index("curl") < seq.index("kdestroy")
    else:
        if "VAULT_TOKEN" not in env_in:
            assert "VAULT_TOKEN" not in out and "BAO_TOKEN" not in out
        if env_in.get("MU2EDAQ_DOTFILES_VAULT_LOGIN") != "on":
            assert curls == []

    # --- binding and other variables
    for var in row.unset:
        assert var not in out, var
    for var in row.keep_env:
        assert out.get(var) == env_in[var], var

    # --- notes: exactly the expected ones (one line each)
    got = h.notes(r.err, "mu2edaq-session")
    assert len(got) == len(row.notes), got
    for rx in row.notes:
        assert any(re.search(rx, n) for n in got), (rx, got)


def test_session_through_the_installed_current_symlink(installed_home, tmp_path, shim_env):
    """The helper is run as ~/.mu2edaq/current/libexec/mu2edaq-session and finds its release."""
    home = installed_home
    h.write_keytab(home / ".krb5" / (h.ACCOUNT + ".keytab"), [h.GROUP_P])
    env = h.base_env(tmp_path, home, shim_env["SHIM_LOG"], {"KRB5CCNAME": h.DELEGATED})
    h.write_cache(tmp_path / "krb", h.DELEGATED, h.PERSON_P)
    r = h.run_helper("bash", home / ".mu2edaq" / "current", h.SESSION, ["--sh", "--login"], env,
                     tmp_path / "work")
    assert r.rc == 0, r.err
    assert h.OURS_RE.match(r.env["KRB5CCNAME"])
    assert r.env["MU2EDAQ_PERSON"] == h.PERSON
    # the repository's people.tsv has no entry for the test person: the defaults apply
    assert r.env["GIT_AUTHOR_EMAIL"] == h.PERSON + "@fnal.gov"
    assert h.read_cache_principal(tmp_path / "krb", r.env["KRB5CCNAME"]) == h.GROUP_P


@pytest.mark.skipif(h.GIT is None, reason="git not installed")
@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_captured_person_commits_under_use_config_only(consumer, rt, tmp_path, shim_env):
    """A6 binding: the person captured from the delegated login ticket comes with all four of
    GIT_AUTHOR_NAME/EMAIL and GIT_COMMITTER_NAME/EMAIL, and git records exactly them under the
    managed .gitconfig's user.useConfigOnly=true (no name or email in any configuration)."""
    home, _, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update(h.git_env(tmp_path, home))
    mode = "--csh" if consumer == "tcsh" else "--sh"
    r = h.run_helper(consumer, rt, h.SESSION, [mode, "--login"], env, tmp_path / "w", after=h.GIT_COMMIT_AFTER)
    assert r.rc == 0 and r.consumer_rc == 0, (r.err, r.out)
    assert r.env.get("MU2EDAQ_PERSON_SRC") == "krb5-login"
    assert h.git_recorded(r.out) == ("Test Persona", h.PERSON + "@example.org") * 2, r.out + r.err


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_nested_shells_are_idempotent(consumer, rt, tmp_path, shim_env):
    """Login, then three nested shells and a re-source on the same tty: nothing changes after
    the first run, and the nested runs make no Kerberos call at all."""
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    log = shim_env["SHIM_LOG"]
    mode = "--csh" if consumer == "tcsh" else "--sh"
    first = h.run_helper(consumer, rt, h.SESSION, [mode, "--login"], env, tmp_path / "w0")
    assert first.rc == 0 and h.OURS_RE.match(first.env["KRB5CCNAME"])
    state = {k: first.env[k] for k in h.KRB_VARS + h.PERSON_VARS if k in first.env}
    assert len(state) == len(h.KRB_VARS) + len(h.PERSON_VARS)
    nested = dict(env)
    nested.update(state)
    for i in range(1, 5):
        open(log, "w").close()
        r = h.run_helper(consumer, rt, h.SESSION, [mode] + (["--login"] if i == 4 else []), nested,
                         tmp_path / ("w%d" % i))
        assert r.rc == 0 and r.code == "" and r.err == "", (i, r.code, r.err)
        assert {k: r.env.get(k) for k in state} == state
        assert [c for c in h.calls(log) if c["cmd"] in ("klist", "kinit", "kdestroy")] == []
    assert h.read_cache_principal(krb_root, state["KRB5CCNAME"]) == h.GROUP_P


def test_a_shell_on_another_tty_gets_its_own_cache(rt, tmp_path, shim_env):
    """tmux/screen/VNC: the inherited group cache is kept (no person), the inherited person
    variables are dropped; a person cache (mu2e-identity --krb) is never inherited."""
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    first = h.run_helper("bash", rt, h.SESSION, ["--sh", "--login"], env, tmp_path / "w0")
    child = dict(env)
    child.update({k: v for k, v in first.env.items() if k in h.KRB_VARS + h.PERSON_VARS})
    child["A3_TTY"] = "/dev/pts/9"
    r = h.run_helper("dash", rt, h.SESSION, ["--sh"], child, tmp_path / "w1")
    assert r.env["KRB5CCNAME"] == first.env["KRB5CCNAME"]  # group cache, no person: kept
    for var in h.PERSON_VARS:
        assert var not in r.env, var
    # now the inherited cache holds a person: a new private cache, the old one untouched
    h.write_cache(krb_root, first.env["KRB5CCNAME"], h.PERSON_P)
    open(shim_env["SHIM_LOG"], "w").close()
    r = h.run_helper("dash", rt, h.SESSION, ["--sh"], child, tmp_path / "w2")
    assert h.OURS_RE.match(r.env["KRB5CCNAME"]) and r.env["KRB5CCNAME"] != first.env["KRB5CCNAME"]
    assert r.env["MU2EDAQ_KRB_TTY"] == "/dev/pts/9"
    assert h.read_cache_principal(krb_root, first.env["KRB5CCNAME"]) == h.PERSON_P
    assert h.calls(shim_env["SHIM_LOG"], "kdestroy") == []


# --------------------------------------------------------------------------------------------
# Timeouts: every call is bounded; a slow KDC or Vault never blocks the login
# --------------------------------------------------------------------------------------------

def _bound(timeout_s, sleep_s):
    # GNU timeout(1) (EL) kills the whole process group, so the helper returns after timeout_s.
    # The fallback (macOS) kills only the shim's shell: its orphaned "sleep" child keeps the
    # capture pipe until it ends, so the helper returns after sleep_s at worst.
    return (timeout_s if h.has_timeout1() else sleep_s) + 4


@pytest.mark.slow
def test_kinit_timeout_leaves_an_empty_private_cache(rt, tmp_path, shim_env):
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update({"MU2EDAQ_DOTFILES_KRB_TIMEOUT": "1", "SHIM_KINIT_SLEEP": "5"})
    r = h.run_helper("bash", rt, h.SESSION, ["--sh", "--login"], env, tmp_path / "w")
    assert r.rc == 0
    assert r.secs < _bound(1, 5), r.secs
    assert h.OURS_RE.match(r.env["KRB5CCNAME"])
    assert r.env["MU2EDAQ_PERSON"] == h.PERSON
    assert h.read_cache_principal(krb_root, r.env["KRB5CCNAME"]) is None
    assert h.notes(r.err, "mu2edaq-session") == [
        "mu2edaq-session: group kinit of %s failed (no answer within 1 s); the private cache is empty"
        % h.GROUP_P]


@pytest.mark.slow
def test_klist_timeout_means_no_person(rt, tmp_path, shim_env):
    """A hung klist: nobody can be identified, so the delegated cache is not destroyed."""
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update({"MU2EDAQ_DOTFILES_KRB_TIMEOUT": "1", "SHIM_KLIST_SLEEP": "4",
                "MU2EDAQ_DOTFILES_KRB_GROUP_KINIT": "never"})
    r = h.run_helper("dash", rt, h.SESSION, ["--sh", "--login"], env, tmp_path / "w")
    assert r.rc == 0
    assert r.secs < _bound(1, 4), r.secs
    assert h.OURS_RE.match(r.env["KRB5CCNAME"])
    assert "MU2EDAQ_PERSON" not in r.env
    assert h.calls(shim_env["SHIM_LOG"], "kdestroy") == []
    assert h.cache_path(krb_root, h.DELEGATED).exists()


@pytest.mark.slow
def test_vault_timeout_still_destroys_the_person_ticket(rt, tmp_path, shim_env):
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update({"MU2EDAQ_DOTFILES_VAULT_LOGIN": "on", "MU2EDAQ_DOTFILES_VAULT_TIMEOUT": "1",
                "SHIM_CURL_SLEEP": "5", "SHIM_CURL_URL_MAP": str(tmp_path / "urlmap")})
    r = h.run_helper("tcsh", rt, h.SESSION, ["--csh", "--login"], env, tmp_path / "w")
    assert r.rc == 0
    assert r.secs < _bound(1, 5), r.secs
    assert "VAULT_TOKEN" not in r.env
    assert not h.cache_path(krb_root, h.DELEGATED).exists()
    assert h.read_cache_principal(krb_root, r.env["KRB5CCNAME"]) == h.GROUP_P
    assert h.notes(r.err, "mu2edaq-session") == [
        "mu2edaq-session: no Vault token: no answer from %s/v1/auth/kerberos/login within 1 s" % h.VAULT_ADDR]


@pytest.mark.slow
def test_kdestroy_timeout_is_one_warning(rt, tmp_path, shim_env):
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update({"MU2EDAQ_DOTFILES_KRB_TIMEOUT": "1", "SHIM_KDESTROY_SLEEP": "4"})
    r = h.run_helper("bash", rt, h.SESSION, ["--sh"], env, tmp_path / "w")
    assert r.rc == 0
    assert r.secs < _bound(2, 6), r.secs
    assert h.OURS_RE.match(r.env["KRB5CCNAME"])
    assert h.notes(r.err, "mu2edaq-session") == [
        "mu2edaq-session: kdestroy of %s got no answer within 1 s" % h.DELEGATED]


# --------------------------------------------------------------------------------------------
# Signals, command line, broken environments
# --------------------------------------------------------------------------------------------

def test_hup_int_quit_are_ignored_during_the_critical_section(rt, tmp_path, shim_env):
    """INT/HUP/QUIT sent while kinit runs do not stop the helper: it finishes and prints code."""
    import signal
    import subprocess
    import time
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env.update({"SHIM_KINIT_SLEEP": "2"})
    proc = subprocess.Popen(["/bin/sh", str(rt / h.SESSION), "--sh", "--login"], env=env, cwd=str(home),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 15
    while not h.calls(shim_env["SHIM_LOG"], "kinit") and time.monotonic() < deadline:
        time.sleep(0.05)
    for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
        proc.send_signal(sig)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err
    assert re.search(rb"export KRB5CCNAME='FILE:/tmp/krb5cc_%s_mu2e_[0-9a-f]{16}';" % h.UID.encode(), out)


@pytest.mark.parametrize("args", [[], ["--sh", "--csh"], ["--sh", "--bogus"], ["login"]])
def test_usage_errors_print_no_code(rt, tmp_path, shim_env, args):
    home, _, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    p = h.run_direct(rt, h.SESSION, args, env)
    assert p.returncode == 2 and p.stdout == ""
    assert "usage: mu2edaq-session" in p.stderr
    assert h.calls(shim_env["SHIM_LOG"]) == []


def test_help_and_version(rt, installed_home, tmp_path, shim_env):
    home, _, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    p = h.run_direct(rt, h.SESSION, ["--help"], env)
    assert p.returncode == 0 and "usage: mu2edaq-session --sh|--csh [--login]" in p.stdout
    version = (h.REPO / "VERSION").read_text().strip()
    # installed release: INSTALLED.sh; working tree: ../VERSION; bare copy: unknown
    p = h.run_direct(installed_home / ".mu2edaq" / "current", h.SESSION, ["--version"], env)
    assert p.returncode == 0 and p.stdout == "mu2edaq-session (mu2edaq-bootstrap) v%s\n" % version
    p = h.run_direct(h.RUNTIME, h.SESSION, ["--version"], env)
    assert p.stdout == "mu2edaq-session (mu2edaq-bootstrap) v%s (working tree)\n" % version
    p = h.run_direct(rt, h.SESSION, ["--version"], env)
    assert p.returncode == 0 and p.stdout == "mu2edaq-session (mu2edaq-bootstrap) unknown\n"


def test_missing_library_changes_nothing(rt, tmp_path, shim_env):
    """A release with a broken lib/: one line, no code, the person's ticket untouched."""
    import shutil
    broken = tmp_path / "broken"
    shutil.copytree(str(rt), str(broken))
    (broken / "lib" / "krb.sh").unlink()
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    p = h.run_direct(broken, h.SESSION, ["--sh", "--login"], env)
    assert p.returncode == 0 and p.stdout == ""
    assert p.stderr.startswith("mu2edaq-session: ") and len(p.stderr.splitlines()) == 1
    assert h.cache_path(krb_root, h.DELEGATED).exists()


def test_no_uid_changes_nothing(rt, tmp_path, shim_env):
    home, krb_root, env, _ = _setup(ROWS[0], tmp_path, shim_env)
    env["SHIM_ID_RC"] = "1"
    p = h.run_direct(rt, h.SESSION, ["--sh", "--login"], env)
    assert p.returncode == 0 and p.stdout == ""
    assert p.stderr == "mu2edaq-session: cannot determine the uid: Kerberos left unchanged\n"
    assert h.cache_path(krb_root, h.DELEGATED).exists()


def test_stdin_is_never_read(rt, tmp_path, shim_env):
    """Neither the helper nor anything it starts reads the terminal's input: with a file as
    stdin, the file offset (shared with every process that inherits the descriptor) stays 0."""
    import os
    import subprocess
    home, _, env, _ = _setup(ROWS[4], tmp_path, shim_env)  # vault login too: the most calls
    typed = tmp_path / "typed-ahead"
    typed.write_bytes(b"typed-ahead\n" * 100)
    with open(str(typed), "rb") as fh:
        p = subprocess.run(["/bin/sh", str(rt / h.SESSION), "--sh", "--login"], env=env, cwd=str(home),
                           stdin=fh, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        assert os.lseek(fh.fileno(), 0, os.SEEK_CUR) == 0
    assert p.returncode == 0 and b"export VAULT_TOKEN=" in p.stdout, p.stderr
