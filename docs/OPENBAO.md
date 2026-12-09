# mu2edaq-bootstrap and OpenBao (Vault)

This document covers the **bootstrap side**: what the login environment of the DAQ group accounts does with the
OpenBao server on mu2e-mgr-01, which knobs control it, and how to switch it on. The **server side** (KV mount,
Kerberos auth method, policies, entities, the keytab migration, rollback) is the runbook of mu2edaq-kerberos:
`docs/OPENBAO.md` in that repository, on the branch `feat/openbao-mgr01` until v1.3.0 is released.

> **Hold.** mu2edaq-kerberos **v1.3.0 is held** on `origin/feat/openbao-mgr01` (174913c): power-recovery mints
> tickets through the sibling checkout, so the release waits for the OpenBao setup (user action U1) and the keytab
> migration with `migrate-keytabs` (U2); merging and tagging then need the user's approval (U6). Until then
> `mu2e-krb` refuses with one line and changes nothing, and `VAULT_LOGIN` and `VAULT_SECRETS` stay **off**. Nothing
> else in mu2edaq-bootstrap depends on the server.

## 1. The server as the bootstrap sees it

| Item | Value | Where it is configured |
|---|---|---|
| Server | OpenBao 2.6.6, cluster `mu2e-vault`, raft, `https://mu2e-mgr-01.fnal.gov:8200` | knob `VAULT_ADDR`; `config/vault.yaml` `addr` |
| KV v2 mount | `mu2edaq` | knob `VAULT_KV_MOUNT`; `vault.yaml` `kv_mount` |
| Kerberos login (SPNEGO) | `auth/kerberos/login` | knob `VAULT_AUTH_PATH`; `vault.yaml` `auth_path` |
| Service keytabs | `mu2edaq/kerberos/<identity>`: `principal`, `keytab_b64` | read by mu2edaq-kerberos (`get-kerberos-ticket`, `mu2e-krb`) |
| Account secrets | `mu2edaq/secrets/<account>/<name>`, one or more fields | read by `mu2edaq-secrets` (map: `config/secrets.yaml`) |

`tools/render-config.py` cross-checks `config/vault.yaml` against the knob defaults in `config/defaults.yaml`
(address, mount, auth path, and `login_at_session_start`/`secrets_enabled` against `VAULT_LOGIN`/`VAULT_SECRETS`)
and refuses to render when they disagree (exit 3).

## 2. What the login environment does

| Piece | Behaviour | Default |
|---|---|---|
| `40-tools` | exports `VAULT_ADDR` and `BAO_ADDR` (each from the `VAULT_ADDR` knob) in interactive shells where they are unset or empty | always |
| `mu2edaq-session` (`20-session`) | with `VAULT_LOGIN=on` and a delegated person ticket: `curl --negotiate --delegation none` POST to `VAULT_ADDR/v1/VAULT_AUTH_PATH` with the **person's** ticket, before that ticket is destroyed; bounded by `VAULT_TIMEOUT` (3 s); emits `VAULT_TOKEN`, `BAO_TOKEN`, `MU2EDAQ_VAULT_TTY` | `VAULT_LOGIN=off` |
| `mu2edaq-secrets` (`70-secrets`) | with `VAULT_SECRETS=on` and a token: `bao kv get -mount=mu2edaq -field=<field> secrets/<account>/<name>` per row of `generated/secrets.tsv` for this account (curl fallback without bao), above `~/.mu2edaq/secrets.env` | `VAULT_SECRETS=off` |
| `mu2e-vault-login` | on demand: kinit the person into a temporary cache (password on `/dev/tty`), SPNEGO login, destroy the temporary cache; emits the same three variables | always available |
| `mu2e-krb <identity>` | `get-kerberos-ticket <identity> --addr ... --kv-mount mu2edaq --base-path kerberos --no-auto-login --cache <private cache>` with the shell's token; needs mu2edaq-kerberos >= 1.3.0 | refuses until v1.3.0 |
| `mu2e-whoami` | Vault address and whether a token is present (never the token), and whether a `~/.vault-token` exists | |
| `status`, report | `vault.addr`, `vault.reachable` (`status` without `--no-network`; the report's `network` check probes `/v1/sys/health` once per host and, when it gets no answer, records why from curl's exit status: `vault.reason` `dns`, `refused`, `timeout`, `tls`, `http:<code>` or `other:<rc>`, and `vault.curl_rc`), `W_VAULT_UNREACHABLE` (its detail names the reason, its hint who fixes it: docs/OPERATIONS.md section 2), `W_SHARED_VAULT_TOKEN` | |
| packages step | `bao` 2.6.6 (same as the server) installed in `~/.local/bin` when missing | |

Properties that hold in every path: the token lives only in the shell environment, bound to the tty (a shell on
another tty drops it); nothing writes `~/.vault-token` (mu2e-krb passes `--no-auto-login` for that reason); the
token never appears in an argv (bao gets it in its environment, curl reads the header from stdin); a Vault that does
not answer within `VAULT_TIMEOUT` is not asked again in the same helper run; a value csh cannot carry is dropped
with a note, never replaced by the file's.

**NOvA.** mu2edaq-kerberos 1.3.0 ranks the environment above an identity set's pin, so with `VAULT_ADDR`/`BAO_ADDR`
exported, `vault-client --org nova` and `get-kerberos-ticket --org nova` would go to the Mu2e server. For NOvA pass
`--addr https://ssivault.fnal.gov:8200`, or run `env -u VAULT_ADDR -u BAO_ADDR get-kerberos-ticket --org nova ...`.

## 3. Why VAULT_LOGIN and VAULT_SECRETS stay off

Decision D13: the placeholders are off until the server side exists and has been verified. With `VAULT_LOGIN=on`
against a server without the Kerberos auth method, every interactive login would print `no Vault token: <why>` and
wait up to `VAULT_TIMEOUT`; the SPNEGO login also costs 30-150 ms per login when it works (DESIGN B.13). With
`VAULT_SECRETS=on` and no secrets under `mu2edaq/secrets/`, the accounts would fall back to `secrets.env` anyway.

Two points are still to be confirmed on the canary: the SPNEGO answer format of OpenBao 2.6.6 (the curl path of
`mu2edaq-secrets` and the token parser assume compact JSON; bao itself needs no parsing), and OpenBao 2.6 deprecating
the built-in Kerberos auth method in favour of the external plugin (the server runbook covers both).

## 4. Switching it on

Prerequisites: the server runbook of mu2edaq-kerberos is done (KV v2 mount `mu2edaq`, Kerberos auth with the
`HTTP/mu2e-mgr-01.fnal.gov` service keytab and its LDAP configuration, policies that let the persons who log in to an
account read `mu2edaq/secrets/<account>/*`), the keytabs are migrated (U2), and mu2edaq-kerberos v1.3.0 is released
(U6) for `mu2e-krb`.

**Step 1: check from one account [account].**

```sh
mu2edaq-dotfiles doctor --vault                  # reachability of VAULT_ADDR
mu2e-vault-login                                 # your password; then:
mu2e-whoami                                      # "token" present, bound to this tty
bao kv get -mount=mu2edaq secrets/$(id -un)/litellm >/dev/null && echo readable   # BAO_TOKEN is in the environment
```

**Step 2: login-time token for one account [account]**, no release needed:

```sh
echo 'MU2EDAQ_DOTFILES_VAULT_LOGIN=on' >> ~/.mu2edaq/dotfiles.env
# log in again with ssh -K (delegated ticket): the banner ends in "vault token"
```

**Step 3: secrets from Vault for one account.** An administrator writes the secret on the server (the value on
stdin, never on the command line: `bao kv put -mount=mu2edaq secrets/mu2eshift/litellm api_key=-`); the row is in
`config/secrets.yaml` (`LITELLM_API_KEY: {name: litellm, field: api_key, accounts: [mu2eshift]}`). Then on the
account:

```sh
echo 'MU2EDAQ_DOTFILES_VAULT_SECRETS=on' >> ~/.mu2edaq/dotfiles.env
env -u MU2EDAQ_SECRETS_LOADED -u LITELLM_API_KEY \
    ~/.mu2edaq/current/libexec/mu2edaq-secrets --sh --file /dev/null | grep -c "LITELLM_API_KEY="  # 1: from Vault
# when it works: remove the key from ~/.mu2edaq/secrets.env
```

**Step 4: fleet-wide [operator].** In one commit, change both files and re-render:

```yaml
# config/defaults.yaml (interactive:)
  VAULT_LOGIN: "on"
  VAULT_SECRETS: "on"
# config/vault.yaml (vault:)
  login_at_session_start: true
  secrets_enabled: true
```

```sh
python3 tools/render-config.py && python3 tools/render-config.py --check
git add config/defaults.yaml config/vault.yaml runtime/generated
```

then release and deploy as usual (`docs/OPERATIONS.md`).

**Rollback** is immediate and per account, without a release: `MU2EDAQ_DOTFILES_VAULT_LOGIN=off` (and
`..._VAULT_SECRETS=off`) in `~/.mu2edaq/dotfiles.env`, or exported in one shell.

## 5. Adding a secret to the map

1. Add a row to `config/secrets.yaml`: `ENV_NAME: {name: <name>, field: <field>, accounts: [<account>...]}` (an
   empty list means every account). Values never go into this repository.
2. `python3 tools/render-config.py` (it renders `runtime/generated/secrets.tsv`), commit, release.
3. An administrator writes `mu2edaq/secrets/<account>/<name>` with that field.

Until Vault is on, the same variable comes from the account's `~/.mu2edaq/secrets.env` (`man secrets.env`).

## 6. References

`man mu2edaq-session`, `man mu2edaq-identity`, `man mu2edaq-secrets`, `man vault.yaml`, `man secrets.yaml`,
`man secrets.env`; `docs/INTERFACES.md` sections 5, 9.7 and 10; `docs/DESIGN.md` B.6-B.8, D6, D13, D19;
mu2edaq-kerberos `docs/OPENBAO.md` (server runbook and keytab migration) and `man vault-client`.
