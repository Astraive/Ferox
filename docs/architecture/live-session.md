# The live session: who logs in, and what starts

This is the access decision for the first live image ([OSB-165](https://github.com/Astraive/Ferox/issues/65), [SYS-006](https://github.com/Astraive/Ferox/issues/60)) and the review of its services ([SYS-007](https://github.com/Astraive/Ferox/issues/61)). It covers the live medium only. An installed system has its own user with a password, and none of the parts below.

## Decision

The local consoles log in an ordinary user named `live`. Administration is a separate step that the person takes by typing `sudo`. No account has a password, and there is no remote login.

Two files hold the reviewed details: [live-session.json](../../image/live-session.json) (identities, home, and a reason for every start) and [root-files.json](../../image/root-files.json) (files made during the build, with a reason each). A build stops when the finished root differs from them.

Every file of the root must have one of three origins:

- a package of the input lock declares it, and it is as the package made it,
- it is in [the profile](../../image/profile/README.md), and the copy in the root is the same byte for byte, or
- `root-files.json` lists it with its producer and its purpose.

[The root of the image](image-root.md) has the whole account.

A file of the profile needs a written reason only where it takes the place of a packaged one. Any other, like the `sudo` rule, is approved by the review of the change that adds it.

| Considered | Why not |
| --- | --- |
| Root logs in directly, as in the first prototype | Every mistyped command and every program runs with full rights, and there is no visible step to administration. |
| `live` with a published password | A shared secret protects nothing, and it would work for any remote login that is added later. |
| Setting a password at each start | It adds a question before the first prompt, and whoever is at the console can restart the medium anyway. |
| Making the user at boot with a service | The login would depend on that service. The account is made while the image is built, so a login needs only `agetty`, `login` and local files. |

`sudo` asks for no password, because there is none to ask for. Whoever has the keyboard of a computer that runs this medium controls the session. `sudo` guards against mistakes, not against that person.

## Who controls each step

| Step | Who or what | Needs |
| --- | --- | --- |
| Start | The person who starts the medium | The medium |
| Login | `agetty` on the screen (`tty1`) and on the first serial port (`ttyS0`) | Local files |
| Administration | The person, with `sudo COMMAND` or `sudo -i` | Local files; each use is logged |
| Back to the ordinary user | The end of that command, or `exit` | Nothing |
| Cancel | Ctrl-C before Enter; nothing has run | Nothing |
| Logout | `exit`; the console offers the next login of `live` | Nothing |

A walk through it:

```console
[live@ferox ~]$ passwd -S root
passwd: You may not view or modify password information for root.
[live@ferox ~]$ sudo passwd -S root
root L 2010-09-19 -1 -1 -1 -1
[live@ferox ~]$ id -un
live
```

If the start itself fails, the rescue shell opens as root on the local console, also without a password.

A login flow is refused when it logs in another account than `live`, or when it needs a unit that is absent, a desktop, or a network connection. In a virtual machine, the login and `sudo` still work when `systemd-logind` and `systemd-userdbd`, the two account services of systemd, both fail.

## Identities and the home

The policy lists every account with its number, role and shell. Exactly one may log in; services have no login shell and a number below 1000. Two identities with the same name or number are refused when the file is read, which the tests do before any build.

`live` has the number 1000 and gets its home from Arch's own `/etc/skel`: three shell files. A further file, other content or another owner stops the build, so nothing personal of a builder can get in.

The installer removes the user, its home and its `sudo` rule from the disk that it writes.

## What starts

The default target is `multi-user.target`, a text login. The automatic login also starts a second service manager, for the user `live`, which starts units of its own. The policy lists what the system's manager may start in `startup`, and what the user's may start in `userStartup`. Both sort units into three groups:

- **Enabled** units start at each boot. Each has a reason in `starts`.
- **On demand** units start when a socket, a timer, the message bus or a device asks, or when another unit fails or ends (`OnFailure=`, `OnSuccess=`). Each has a reason in `onDemand`.
- **Installed** units are only files. Nothing starts them unless a person does.

The [table of the built image](../../tests/boot/observed/services.json) gives the group, the origin and the requirements of each unit, for both managers. [units.py](../../image/ferox_image/units.py) works it out from the unit files, without starting anything.

A build stops when

- the default target of either manager is another one than the policy names, or the system's does not lead to both logins, or a login needs a desktop, waits for a connection, or requires a unit that is absent;
- units wait for each other in a loop;
- a unit of either manager starts, or could be triggered, without a reviewed reason;
- the policy names a unit that no longer starts; or
- a socket listens on a network address.

The generators of systemd run only at boot. The policy names what they add, such as the serial login. The virtual machine test compares the units that both managers of a guest really started with the policy.

## When an optional service fails

Units that are wished for (`Wants=`) may be absent or fail; units that are required (`Requires=`) may not. If NetworkManager fails, both logins still open. `systemctl is-system-running` then says `degraded`, and `systemctl --failed` names the service. The ordinary boot test still counts any failed unit as a failure of the image.

A login does wait until NetworkManager has started or failed, as on every systemd system, but never for a connection.

## The zero-profile baseline

The image has to be usable without a selected profile, a desktop, an account or a remote step ([VER-004](https://github.com/Astraive/Ferox/issues/134)). [zero_profile.py](../../image/ferox_image/zero_profile.py) judges that part by part from what one offline start of the ISO shows: files of a profile, the default target and the started units, what was typed before the prompt, the network addresses that listen, the units that ask a repository, and one administrative read with `sudo`. A part whose observation is absent is "Not run", and so are all of them when the image, the revision or the target is not named exactly.

## Without Scud, Glint and a registry

The image has no Scud and no Glint, and nothing of the start or the login looks for them ([BRG-002](https://github.com/Astraive/Ferox/issues/137), [BRG-003](https://github.com/Astraive/Ferox/issues/138)). The first program that asks is `ferox-status`, when a person runs it after the login:

```text
pacman   available: 189 packages
scud     unavailable: the package engine is not on this system
glint    unavailable: the desktop customization is not on this system
profile  none selected
```

It looks for the two commands and asks each one that is there for its version, for 5 seconds at most. It starts no service, uses no network and changes nothing. How the two will offer more than a command is not decided yet.

[live_integration_test.py](../../tests/boot/live_integration_test.py) puts stand-ins for both commands into the root before its first program runs. They count who calls them, and one set answers only after a minute. The kernel's own tables count the TCP connections and UDP datagrams that programs try to send, over IPv4 and IPv6, also those that find no route. Raw packets are not counted. An early client fails the test and is named, and a failed connection over IPv6 before the login is counted. Another start uses the unchanged ISO: it has to have no volume, program, unit, file or profile of an optional part, and exactly the packages of the input lock. With another volume attached, the same start is no evidence of absence, whether the volume was used or not.

The decisions can be repeated from [prelogin-client-boundary-comparison.json](../../tests/boot/observed/prelogin-client-boundary-comparison.json) and [bare-boot-witness-comparison.json](../../tests/boot/observed/bare-boot-witness-comparison.json) with [integration.py](../../image/ferox_image/integration.py).

## Check it

```sh
python3 -B scripts/record-evidence.py --check OSB-165 OSB-166 OSB-167 OSB-170 OSB-171 OSB-172 OSB-173 OSB-174 OSB-175
sudo python3 -B scripts/check-live-root.py ROOT     # ROOT: the unpacked airootfs.sfs of an ISO
python3 -B tests/boot/live_session_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/session-bios
python3 -B tests/boot/live_baseline_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/baseline-bios
python3 -B tests/boot/live_integration_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/integration-bios
```

The records use made-up unit trees. [tests/boot/observed](../../tests/boot/observed) holds the receipts of the virtual machine test, each with its ISO digest and run. After a change of the packages or the profile, read what the build reports, decide on each unit, account or file, and write the reason into the policy.

## Limits

Seen only in QEMU with KVM, on BIOS and UEFI, without a network card. Physical computers, Wi-Fi, a TPM and other architectures are not covered. The review reads what systemd's own files and links say; it does not judge what each program does. Units that systemd or a program asks for by name, such as those for shutting down, for sleep or for Ctrl-Alt-Del, are only listed as installed.
