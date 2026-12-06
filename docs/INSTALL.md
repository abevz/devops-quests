# Installation and operations

[Project overview](../README.md) · [Release verification](RELEASING.md)

Run commands from the project directory, not from `docs/`.

**Web terminal = remote shell inside sandboxes. Run only locally or on a trusted
network behind TLS and authentication.** The trusted backend controls Docker and
therefore has host-administrator privileges. This is not a public multi-tenant service.
There is no default account or password.

## Requirements

- Native Linux x86_64, Docker Engine, Docker Compose v2 and a working cgroup v2 host.
- 4 vCPU / 8 GB RAM minimum for the complete curriculum; leave host headroom.
- At least 40 GB free disk for images, build cache and persistent Lab data; 60 GB is
  more comfortable. The first source install on clean Ubuntu used 4.81 GB of Docker
  images, 0.70 GB of offline asset files and a 1.14 GB kind volume after level 1.
  Allow several GB of network downloads; OS packages, tools and build dependencies
  add traffic beyond image layers. Exact GHCR transfer size is release dependent.
- Nested containers and privileged kind nodes must be permitted. The learner's
  workstation is non-root and has no host Docker socket. Only the backend controls it.
- Kubernetes, Helm and GitOps Labs require host limits of at least 512 inotify
  instances and 524288 watches per user. See [inotify for Kubernetes-backed Labs](#inotify-for-kubernetes-backed-labs).
- amd64 only. macOS/Windows Docker Desktop are **not supported**: host-network firewall
  helpers require access to the Linux engine's network namespace. These platforms
  have not been qualified; use a Linux VM instead.

Reference measurements on a Linux guest with 4 vCPU / 8 GiB and a 6 GiB / 3 CPU
application budget, running one profile at a time:

| Profile | Topology | Sampled application memory peak |
| --- | --- | ---: |
| Kubernetes | private three-node kind cluster + workstation | 4.46 GiB |
| Ansible | controller + three SSH targets | 2.51 GiB |
| OpenTofu | local providers, state and private nested Docker | 2.97 GiB |
| Helm | private cluster, local charts and volumes | 4.78 GiB |
| GitOps | private cluster, Gitea and Argo CD | 5.37 GiB |

These measurements cover the supplied examples, not arbitrary additional workloads.
Cold Kubernetes/GitOps preparation can take 10–15 minutes. Source image builds can
need substantially more time and temporary disk than pulling published artifacts.
A clean Ubuntu 24.04 source installation reached an authenticated app within 5m14s
after its OS prerequisites were installed, on the test connection. This is an observed
upper bound for that run, not a promised installation time; cluster preparation is separate.

### inotify for Kubernetes-backed Labs

A multi-node kind Lab running alongside the quest sandbox kind cluster can exhaust
a host limit of 128 inotify instances per user. When that happens, kube-proxy can
enter a crash loop with `fsnotify watcher init: too many open files`.

On the Linux host running the application and Docker Engine, set the following
values in `/etc/sysctl.d/99-kind-inotify.conf`. Keep any higher values already configured.

```ini
fs.inotify.max_user_instances=512
fs.inotify.max_user_watches=524288
```

Apply the settings on that host.

```sh
sudo sysctl --system
```

## Quick start

Download a tagged release and verify its `SHA256SUMS` as described in
[RELEASING.md](RELEASING.md). From its extracted directory, on Linux:

```sh
docker compose up --build
```

The backend listens on **127.0.0.1:8766**. With both `DQ_ADMIN_USER` and
`DQ_ADMIN_PASSWORD` unset, no account is created automatically. If both are supplied
for the first start, the backend initializes that administrator; skip `init-admin`
in that case. Otherwise, in another terminal, explicitly create the first administrator:

```sh
docker compose exec app python -m devops_quests init-admin --username demo
```

Enter your own password at the hidden prompt (12–128 characters), then sign in at
<http://127.0.0.1:8766/>. `config.example.env` documents optional first-start environment
variables; populated `.env` files are ignored by Git. Never put passwords in shell history.

Contributors can also use `make up` to build pinned local assets, or supply a verified local release image bundle for installation
tests. No GitHub publication is required for source builds.

## Source installation

Python 3.12+, Node.js 22+, Go and Docker are required to build all offline assets.

For the manual account-creation steps below, leave both `DQ_ADMIN_USER` and
`DQ_ADMIN_PASSWORD` unset. If you supply both for the first start, omit `init-admin`.

```sh
make install
make up
.venv/bin/python -m devops_quests init-admin --username demo
```

`make up` prepares checksum-verified tools and immutable images before starting the
loopback server. Subsequent starts reuse those assets. Never run the app as an untrusted
host user: Docker access is administrative access.

[cloud-init.example.yaml](../deploy/cloud-init.example.yaml) prepares a fresh Ubuntu VM
and starts a verified tagged release with Compose. Supply your own SSH key through the
VM manager. Reach the loopback app with SSH forwarding, then create the first app admin
explicitly; the VM example contains no app credentials.

## Data, backup and removal

Default state is `.state/runtime/`: `progress.db` holds accounts, progress, saved Lab
records and pending briefing hints. `.state/runtime/labs/<id>/` holds ownership journals
and client files. Lab workspaces/target changes also live in owned containers and Docker
volumes; stopping saves them, deleting a Lab removes them. Processes and PTYs do not
survive Stop/Continue.

A database-only backup is not a complete Lab backup. Stop every Lab and the application,
copy `.state/`, then preserve the owned container writable layers and named volumes if
workspace/target changes are needed. See [LABS.md](LABS.md) for the scope. Keep
backups outside the source tree and test restoration before relying on them.

`docker compose down` stops the backend and preserves data. Delete Labs through the UI
first; `reset` removes only Training Bay resources, not saved Labs. After confirming that
no saved data is needed, remove this installation's `.state/` and image cache. Do not use
global Docker prune commands: another installation may share the daemon.

## Updates

For a native systemd installation whose unit is `devops-quests.service`, persist
these application settings in a drop-in (the operator's deployment JSON is a
different configuration file):

```ini
# /etc/systemd/system/devops-quests.service.d/update-notice.conf
[Service]
Environment=DQ_UPDATE_CHECK=1
Environment=DQ_UPDATE_HINT=deploy
```

Create the directory/file as root, then run `sudo systemctl daemon-reload` before
the next normal deployment. The deployment restarts the application and picks up
the settings. Do not restart an active sandbox just to enable a notice. With an
operator installed under `/opt/devops-quests/operator`, the default command shown
in the UI is `sudo /opt/devops-quests/operator/deploy.sh vX.Y.Z`.

Updates use a new immutable tag and verified assets. Stop active attempts/Labs and resolve
pending briefing hints first, back up all persistent data, and follow the rollback checks
in [RELEASING.md](RELEASING.md). Keep the old release and images until restoration is
verified. Saved Labs pin their runtime asset version; incompatible versions fail closed.


### Optional admin release notice

The menu and Profile / Settings show the installed release version and short commit
only after sign-in. `RELEASE.json` is authoritative for release installs; source
checkouts use the installed Python package version and Git commit, or `dev`.

Update checks are **off by default**. To opt in, set `DQ_UPDATE_CHECK=1` in the
installation environment. The backend checks the configured repository's latest
stable GitHub release in the background, with a five-second timeout and at most one
attempt per 24 hours. Attempts and results are cached in `update-check-*.json` in
the server state directory, including failed attempts. Network errors do not interrupt
gameplay. No GitHub token is required or sent.

- `DQ_UPDATE_REPO=abevz/devops-quests` selects the source repository; a fork can be
  selected explicitly as `owner/repository`.
- `DQ_UPDATE_HINT=none` shows release notes without installation advice.
- `DQ_UPDATE_HINT=compose` also links to this update section.
- `DQ_UPDATE_HINT=deploy` also provides a command to copy; the default prefix is
  `sudo /opt/devops-quests/operator/deploy.sh`. Set `DQ_UPDATE_DEPLOY_COMMAND` if
  your separately maintained release operator has a different location.

For Compose, put the chosen settings in `.env` and recreate the backend with
`docker compose up -d`. For source installs, export them before `make up`. For
systemd, put them in the service's environment/drop-in and reload the unit before
the next operator-managed restart. See the private operator's installation guide
for that host's configuration paths. Do not put these app settings into its
separate deployment/smoke-credential JSON file.

Only administrators receive the notice and its command/documentation hint; ordinary
accounts cannot fetch that information. Copying a command never executes it. The
web UI has no upgrade operation, and a notice does not install or restart anything.

### Navigation layout

On desktop, the menu button switches between the full menu and a 64 px icon rail.
Labels remain available on hover and keyboard focus; the compact logo's tooltip
includes the build identity and any admin update notice. The setting is stored
locally per account and installation base path. If browser storage is unavailable,
the menu stays expanded. The terminal is fitted again when its available width
changes. Narrow screens keep an overlay menu, closed by default, independent of
the desktop rail preference.
