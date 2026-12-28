# Look at the live system by hand

These checks show what the live system is made of and how it is doing. They use only the ordinary tools of the base, work without a network and a desktop, need no `sudo`, and change nothing. No program of Ferox, Scud or Glint is asked ([SYS-013](https://github.com/Astraive/Ferox/issues/1034)).

Start the ISO, wait for the prompt `[live@ferox ~]$`, and type any of them:

| Question | Command | A healthy live system |
| --- | --- | --- |
| Which system is it? | `cat /etc/os-release` | `ID=ferox` |
| Which kernel runs? | `uname -srm` | `Linux`, a version and `x86_64` |
| Who am I? | `id` | `uid=1000(live)` |
| What is the root made of? | `findmnt /` | one `overlay` |
| How much room is left for changes? | `df -h /` | up to 256M, in memory |
| Which drives are there? | `lsblk` | the medium, with type `rom`, `disk` or `part`, and the packed root as a `loop` |
| How much memory is free? | `free -m` | a line `Mem:` |
| Which programs run? | `ps -e` | `systemd` is number 1 |
| Which services run? | `systemctl list-units --type=service --state=running --no-pager` | `systemd-logind.service` among them |
| Did a service fail? | `systemctl list-units --failed --no-pager` | `0 loaded units listed` |
| What does the start aim at? | `systemctl get-default` | `multi-user.target`, which is a text console |
| What is installed? | `pacman -Q` | one line for each package, `linux` among them |
| Which network interfaces are there? | `ip -br link` | `lo`, and the computer's own cards |
| What time is it? | `timedatectl status` | a clock that says honestly whether it is synchronized |

## When a check does not work

A missing tool is a fault of the image, and the shell says so: `bash: line 1: lsblk: command not found`, with the exit status 127. No other check depends on it, so go on with the rest. `pacman` also says at each query that it has no package lists; that is a hint and no fault.

## What this does not show

It is a look at one running system. It says nothing about an installed system, about a computer that nobody has tested, or about installing and removing packages. For more, see [the tasks at the terminal](../architecture/live-terminal.md#tasks-at-the-terminal).

The guest test [live_system_test.py](../../tests/boot/live_system_test.py) reads this table and types every command of it.
