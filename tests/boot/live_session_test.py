#!/usr/bin/env python3
"""Check who logs in, how administration works and what starts, in the running live system.

Each boot uses the unchanged ISO. Faults come from systemd credentials that the virtual machine hands over.
"""

from pathlib import Path
import re
import sys

from guest_cases import main
from serial_vm import LIVE_PROMPT

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import live_session  # noqa: E402

POLICY = live_session.decode((ROOT / "image/live-session.json").read_bytes())
WHO = 'printf "%s %s %s" "$(id -un)" "$(id -u)" "$(tty)"'
LIVE = "live 1000 /dev/ttyS0"
STATE = "systemctl is-system-running"
FAILED = "systemctl list-units --failed --plain --no-legend"
# What is up now, and what the first process has started since, also if it has ended again.
STARTED = ("{ systemctl list-units --all --plain --no-legend --full --state=active,activating,failed; "
           "sudo journalctl -b -o json --output-fields=UNIT _PID=1 JOB_TYPE=start "
           """| sed -n 's/.*"UNIT":"\\([^"]*\\)".*/\\1/p'; } | awk '{ print $1 }' | sort -u""")
# The same for the service manager of each user who logged in.
USER_STARTED = ("{ systemctl --user list-units --all --plain --no-legend --full --state=active,activating,failed; "
                "sudo journalctl -b -o json --output-fields=USER_UNIT JOB_TYPE=start "
                """| sed -n 's/.*"USER_UNIT":"\\([^"]*\\)".*/\\1/p'; } | awk '{ print $1 }' | sort -u""")
MARKER = "/etc/ferox-administration-marker"
# The program of a service is replaced by one that fails at once.
BROKEN = "[Service]\nExecStart=\nExecStart=/usr/bin/false\nRestart=no\n"


def words(text):
    return text.split()


def failed_units(cases, vm):
    return [line.split()[0] for line in cases.ask(vm, FAILED).splitlines()]


def commands_logged(cases, vm, text):
    """How often sudo logged this command."""
    return int(cases.ask(vm, f"sudo journalctl -b -q -t sudo --no-pager | grep -c 'COMMAND=.*{text}'"))


def ordinary_session(cases):
    with cases.boot("ordinary") as vm:
        cases.log_in(vm)
        first_login, first = cases.ask(vm, WHO), cases.ask(vm, "echo $XDG_SESSION_ID")
        interfaces = [line.split()[0] for line in cases.ask(vm, "ip -br link").splitlines()]
        state = cases.ask(vm, STATE)
        cases.case("OSB-175/login-without-network", "Boot with no network interface.",
                   expected="The terminal path completes using local prerequisites.",
                   require={"who": LIVE, "interfaces": ["lo"], "state": "running"},
                   observed={"who": first_login, "interfaces": interfaces, "state": state})
        cases.case("OSB-176/ordinary-start", "Start with NetworkManager, an optional service, in good order.",
                   expected="Record the ordinary local startup state.",
                   require={"state": "running", "failed": [], "NetworkManager": "active"},
                   observed={"state": state, "failed": failed_units(cases, vm),
                             "NetworkManager": cases.ask(vm, "systemctl is-active NetworkManager.service")})

        observed = words(cases.ask(vm, STARTED, 120))
        user = words(cases.ask(vm, USER_STARTED, 120))
        cases.case("OSB-177/planned-and-observed",
                   "Compare what the guest and the live user's service manager started with image/live-session.json.",
                   expected="Each observed activation maps to an approved path.",
                   require={"unexpected": [], "loginsObserved": sorted(POLICY.logins), "userUnexpected": [],
                            "userPlannedNotObserved": []},
                   observed={"unexpected": live_session.unexpected(POLICY.system, observed), "started": len(observed),
                             "loginsObserved": sorted(set(observed) & set(POLICY.logins)),
                             "onDemandObserved": sorted(set(observed) & POLICY.system.on_demand.keys()),
                             "plannedNotObserved": sorted(POLICY.system.starts.keys() - set(observed)),
                             "userStarted": user, "userUnexpected": live_session.unexpected(POLICY.user, user),
                             "userPlannedNotObserved": sorted(POLICY.user.starts.keys() - set(user))},
                   limits=("A unit whose start condition is not met counts as started, because systemd ran its job.",))

        listeners = [line.split()[4] for line in cases.ask(vm, "ss -H -l -t -u -n").splitlines()]
        cases.case("OSB-170/local-access-only", "List the network addresses that listen, and the sessions.",
                   expected="The baseline exposes only approved local access.",
                   require={"networkListeners": [], "vsockListeners": [], "remoteSessions": 0,
                            "sessionTerminals": ["tty1", "ttyS0"]},
                   observed={"networkListeners": listeners,
                             "vsockListeners": cases.ask(vm, "ss -H -l --vsock 2>/dev/null").splitlines(),
                             "remoteSessions": int(cases.ask(
                                 vm, "for s in $(loginctl list-sessions --no-legend | awk '{ print $1 }'); do "
                                     "loginctl show-session $s -P Remote; done | grep -c yes")),
                             "sessionTerminals": sorted(words(cases.ask(vm, "ps -o tty= -C bash | sort -u")))})

        status, refused = cases.run(vm, "passwd -S root")
        locked = words(cases.ask(vm, "sudo passwd -S root"))[:2]
        cases.case("OSB-168/requested-administration",
                   "Ask for root's account state, first as the live user, then with sudo.",
                   expected="Show the requested operation and clear return to the ordinary context.",
                   require={"withoutSudo": "refused", "withSudo": ["root", "L"], "logged": 1, "after": LIVE},
                   observed={"withoutSudo": "refused" if status else refused, "withSudo": locked,
                             "logged": commands_logged(cases, vm, "/passwd -S root"), "after": cases.ask(vm, WHO)})

        vm.settle()
        vm.send(f"sudo touch {MARKER}")
        vm.expect(re.escape(f"sudo touch {MARKER}"), 30 * cases.slow)
        vm.send("\x03")
        vm.expect(LIVE_PROMPT, 30 * cases.slow)
        cases.case("OSB-168/cancelled-administration", "Type an administrative command and cancel it with Ctrl-C.",
                   expected="Record no administrative change and return to the local shell.",
                   require={"marker": "absent", "logged": 0, "after": LIVE},
                   observed={"marker": cases.ask(vm, f"test -e {MARKER} && echo present || echo absent"),
                             "logged": commands_logged(cases, vm, "touch"), "after": cases.ask(vm, WHO)})

        root = cases.ask(vm, "sudo id -un")
        vm.settle()
        vm.send("exit\r")
        vm.challenge(LIVE_PROMPT, 60 * cases.slow)
        second = cases.ask(vm, "echo $XDG_SESSION_ID")
        cases.case("OSB-165/local-boot-administration-logout",
                   "Boot without a network, administer with sudo, log out, and get the next login.",
                   expected="The person at the console controls each transition without a remote dependency.",
                   require={"firstLogin": LIVE, "administration": "root", "newSession": True, "nextLogin": LIVE,
                            "passwords": 0},
                   observed={"firstLogin": first_login, "administration": root, "newSession": first != second,
                             "nextLogin": cases.ask(vm, WHO),
                             "passwords": int(cases.ask(vm, "sudo grep -c -v '^[^:]*:[!*]' /etc/shadow"))})


def account_services_unavailable(cases):
    broken = ("systemd-logind.service", "systemd-userdbd.service")
    with cases.boot("no-account-services",
                    credentials={f"systemd.unit-dropin.{unit}": BROKEN for unit in broken}) as vm:
        cases.log_in(vm)
        cases.case("OSB-165/account-services-unavailable", f"Start with {' and '.join(broken)} failing.",
                   expected="Local access needs no account service, so the login and sudo still work.",
                   require={"who": LIVE, "administration": "root", "logind": "failed", "userdbd": "failed"},
                   observed={"who": cases.ask(vm, WHO), "administration": cases.ask(vm, "sudo id -un"),
                             "logind": cases.ask(vm, "systemctl is-active systemd-logind.service"),
                             "userdbd": cases.ask(vm, "systemctl is-active systemd-userdbd.service"),
                             "failed": failed_units(cases, vm)})


def optional_service_failed(cases):
    with cases.boot("optional-failed", credentials={"systemd.unit-dropin.NetworkManager.service": BROKEN}) as vm:
        cases.log_in(vm)
        cases.case("OSB-176/optional-service-failed", "Make only NetworkManager fail.",
                   expected="Expose a degraded state while retaining an accessible local terminal.",
                   require={"state": "degraded", "failed": ["NetworkManager.service"], "who": LIVE,
                            "administration": "root"},
                   observed={"state": cases.ask(vm, STATE), "failed": failed_units(cases, vm),
                             "who": cases.ask(vm, WHO), "administration": cases.ask(vm, "sudo id -un")})


def injected_unit(cases):
    name = "ferox-injected-marker.service"
    unit = "[Unit]\nDescription=Injected by the test\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/bin/true\n"
    with cases.boot("injected", credentials={
            f"systemd.extra-unit.{name}": unit,
            "systemd.unit-dropin.multi-user.target": f"[Unit]\nWants={name}\n"}) as vm:
        cases.log_in(vm)
        observed = words(cases.ask(vm, STARTED, 120))
        cases.case("OSB-177/injected-unit", "Start one harmless unit that the policy does not know.",
                   expected="Flag the unexpected consumer even if the shell works.",
                   require={"unexpected": [name], "who": LIVE, "state": "running"},
                   observed={"unexpected": live_session.unexpected(POLICY.system, observed), "who": cases.ask(vm, WHO),
                             "state": cases.ask(vm, STATE)})
        cases.ask(vm, f"systemd-run --user --quiet --wait --unit={name} /usr/bin/true", 120)
        cases.case("OSB-177/injected-user-unit", "Run one harmless unit of that name in the live user's manager.",
                   expected="Flag the unexpected consumer even if the shell works.",
                   require={"unexpected": [name], "who": LIVE},
                   observed={"unexpected": live_session.unexpected(
                       POLICY.user, words(cases.ask(vm, USER_STARTED, 120))), "who": cases.ask(vm, WHO)})


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [ordinary_session, account_services_unavailable, optional_service_failed,
                                      injected_unit]))
