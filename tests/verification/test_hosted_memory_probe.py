from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/probe-hosted-memory.yml"
# Pin this standalone workflow to a single manual, read-only entry point.
PREFIX = (
    "name: Observe hosted memory bound\n"
    "'on':\n"
    "  workflow_dispatch:\n"
    "permissions: {}\n"
    "\n"
    "jobs:\n"
    "  observe:\n"
    "    if: github.ref == 'refs/heads/main'\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 3\n"
    "    steps:\n"
    "      - name: Classify twice-sampled memory observability\n"
    "        shell: bash\n"
    "        run: |\n"
)
INDENT = " " * 10
LAUNCHER = INDENT + "/usr/bin/python3 -I -B - <<'PY'\n"
TERMINATOR = INDENT + "PY\n"
PROC=0x9fa0
CGROUP2=0x63677270
NSFS=0x6e736673
PID=9011
HOST=b"MemTotal: 15000000 kB\nMemAvailable: 12582912 kB\n"
MOUNT=b"31 12 0:81 / /sys/fs/cgroup rw,nosuid,nodev,noexec - cgroup2 cgroup rw\n"
G=1024**3
PATH="/sys/fs/cgroup/parent/leaf"

class Fake:
    def __init__(self,*,membership=b"0::/parent/leaf\n",mount=MOUNT,host=HOST,lmax=b"max\n",pmax=b"1073741824\n",
                 lcurrent=b"1000\n",pcurrent=b"536870912\n"):
        self.nodes={}
        dirs=["/","/proc",f"/proc/{PID}","/sys","/sys/fs","/sys/fs/cgroup","/sys/fs/cgroup/parent",PATH,f"/proc/{PID}/ns"]
        for p in dirs:
            isproc=p.startswith("/proc")
            iscgroup=p.startswith("/sys/fs/cgroup")
            self.add(p,stat.S_IFDIR,PROC if isproc else CGROUP2 if iscgroup else 0,20 if isproc else 31 if iscgroup else 10)
        ns=f"/proc/{PID}/ns/cgroup"
        self.add(ns,stat.S_IFREG,NSFS,40,ino=4026531835)
        self.links={"/proc/self":str(PID),ns:"cgroup:[4026531835]"}
        self.ns_type=0x02000000
        self.ns_id=5
        for p,data in [(f"/proc/{PID}/mountinfo",mount),(f"/proc/{PID}/cgroup",membership),("/proc/meminfo",host)]:
            self.add(p,stat.S_IFREG,PROC,20,data)
        for owner,maxval,current in (("/sys/fs/cgroup/parent",pmax,pcurrent),(PATH,lmax,lcurrent)):
            self.add(owner+"/memory.max",stat.S_IFREG,CGROUP2,31,maxval)
            self.add(owner+"/memory.current",stat.S_IFREG,CGROUP2,31,current)
        self.p=PID
        self.opens=[]
        self.close_count=0
        self.first_path=None

    def add(self,p,mode,fs,mnt,data=b"",ino=None):
        dev=os.makedev(0,81 if fs==CGROUP2 else 80)
        self.nodes[p]=[mode,fs,mnt,data,len(self.nodes)+100 if ino is None else ino,dev]

    def getpid(self): return self.p
    def open(self,name,parent=None,*,directory=False,follow_ns=False):
        self.opens.append((str(name),parent,directory,follow_ns))
        path=name if parent is None else parent.rstrip("/")+"/"+name
        if path not in self.nodes: raise FileNotFoundError()
        if path in self.links and not follow_ns: raise OSError("simulated link unable to open")
        if directory and self.nodes[path][0]!=stat.S_IFDIR: raise NotADirectoryError()
        return path
    def readlink(self,name,parent):
        path=parent.rstrip("/")+"/"+name
        return self.links[path]
    def close(self,fd): self.close_count+=1
    def info(self,fd):
        mode,fs,mnt,data,ino,dev=self.nodes[fd]
        return SimpleNamespace(st_mode=mode,st_ino=ino,st_dev=dev)
    def filesystem(self,fd): return self.nodes[fd][1]
    def mount_id(self,fd): return self.nodes[fd][2]
    def namespace_type(self,fd): return self.ns_type
    def namespace_id(self,fd): return self.ns_id
    def read(self,fd,limit,guard=lambda:None):
        return self.nodes[fd][3][:limit]

def extract_code(raw):
    """Read the sole inline probe without requiring a YAML dependency."""
    text = raw.decode("ascii")
    if any(ord(char) < 32 and char not in "\n\t" for char in text):
        raise ValueError("unexpected workflow control character")
    prefix = (PREFIX + LAUNCHER).splitlines(keepends=True)
    lines = text.splitlines(keepends=True)
    if (
        lines[:len(prefix)] != prefix
        or len(lines) <= len(prefix) + 1
        or lines.count(LAUNCHER) != 1
        or lines.count(TERMINATOR) != 1
        or lines[-1] != TERMINATOR
    ):
        raise ValueError("unexpected workflow layout or heredoc boundaries")
    body = lines[len(prefix):-1]
    if any(line != "\n" and not line.startswith(INDENT) for line in body):
        raise ValueError("unexpected workflow body indentation")
    return "".join(line[len(INDENT):] if line != "\n" else line for line in body)


class WorkflowLayoutTests(unittest.TestCase):
    def test_manual_only_and_scoped(self):
        body = extract_code(WORKFLOW.read_bytes())
        self.assertTrue(body.strip())
        compile(body, "workflow-inline", "exec")
        for forbidden in ("subprocess", "/dev/kvm", "/dev/mem", "https://", "secrets.", "chmod"):
            self.assertNotIn(forbidden, body)

    def test_rejects_ambiguous_or_out_of_scope_workflow_layout(self):
        raw = WORKFLOW.read_bytes()
        launcher = LAUNCHER.encode("ascii")
        terminator = TERMINATOR.encode("ascii")
        mutations = {
            "other trigger": raw.replace(b"workflow_dispatch:", b"push:", 1),
            "repeated launcher": raw.replace(launcher, launcher * 2, 1),
            "repeated terminator": raw + terminator,
            "missing terminator": raw.removesuffix(terminator),
            "trailing YAML": raw + b"  other_job:\n",
            "outdented body": raw.replace(launcher, launcher + b"        # outdented\n", 1),
            "CRLF": raw.replace(b"\n", b"\r\n"),
            "non-ASCII": raw.replace(terminator, b"          # \xff\n" + terminator, 1),
        }
        for change, candidate in mutations.items():
            with self.subTest(change=change), self.assertRaises(ValueError):
                extract_code(candidate)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux-specific probe ABI")
class ProbeTests(unittest.TestCase):
    def setUp(self):
        body = extract_code(WORKFLOW.read_bytes())
        self.m = {"__name__": "fixture_not_main"}
        exec(compile(body, "workflow-inline", "exec"), self.m)

    def call(self, a, b=None):
        return self.m["estimate"](
            self.m["snapshot"](a, lambda: None),
            self.m["snapshot"](b or a, lambda: None),
        )

    def test_only_reviewed_kernel_family_reaches_the_adapter(self):
        accepted = ("7.0.0-1020-azure", "7.0.0-1031-azure")
        rejected = (
            "6.8.0-1030-azure", "7.1.0-1010-azure", "7.00.0-1020-azure",
            "70.0.0-1020-azure", "8.0.0-1000-azure", "7.0.1-1020-azure", "7.0",
            "7.0.0-1018-aws", "7.0.0-1020-generic", "7.0.0-azure",
            "7.0.0-01020-azure", "7.0.0-\u0661\u0660\u0662\u0660-azure",
            "7.0.0-" + "1" * 4096 + "-azure", "7.0.0-1020-azure\n",
            "7.0.0-1020-azure-extra", "7.0.0-0-azure",
        )
        for kernel in (*accepted, *rejected):
            # Keep failure output bounded even for a malformed or oversized release.
            with self.subTest(kernel=kernel[:40], length=len(kernel)):
                uname = SimpleNamespace(
                    sysname="Linux", nodename="fixture", release=kernel,
                    version="#1 fixture", machine="x86_64",
                )
                distro = {"ID": "ubuntu", "VERSION_ID": "24.04"}
                with (
                    patch.object(self.m["os"], "uname", return_value=uname),
                    patch.object(self.m["platform"], "freedesktop_os_release", return_value=distro),
                    patch.dict(self.m, {
                        "Linux": lambda: self.fail("unsupported runner opened the adapter"),
                    }),
                    redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertIs(self.m["supported"](), kernel in accepted)
                    if kernel in rejected:
                        self.assertEqual(self.m["main"](), 2)
                        self.assertEqual(out.getvalue(), "unsupported_runner\n")

    def test_unlimited_leaf_does_not_hide_finite_ancestor(self):
        self.assertEqual(self.call(Fake()),G//2)

    def test_maximum_of_two_usages_and_least_host_sample(self):
        self.assertEqual(self.call(Fake(pmax=b"8589934592\n",pcurrent=b"1073741824\n"),
            Fake(pmax=b"8589934592\n",pcurrent=b"3221225472\n")),5*G)
        self.assertEqual(self.call(Fake(pmax=b"max\n"),Fake(pmax=b"max\n",host=b"MemAvailable: 4194304 kB\n")),4*G)

    def test_true_root_has_no_nonroot_controller_requirement(self):
        f=Fake(membership=b"0::/\n")
        self.assertEqual(self.call(f),12*G)
        self.assertFalse(any(x[0].startswith("memory.") for x in f.opens))

    def test_group_path_normalization_and_ambiguity_must_hold(self):
        for bad in (b"0:://bad\n",b"0::/parent/../leaf\n",b"0::/parent/./leaf\n",b"0::/parent/leaf/\n",b"0::/parent\\x2fleaf\n",
            b"0::/\n0::/\n",b"1:memory:/\n0::/\n",b"0::/without-newline"):
            with self.subTest(bad=bad),self.assertRaises(self.m["Hold"]):
                self.call(Fake(membership=bad))

    def test_unsafe_mounts_and_same_device_nested_mounts_hold(self):
        for mode in ("duplicate","wrong-root","wrong-filesystem","member-fd-other-mount","memory-fd-other-mount"):
            with self.subTest(mode=mode),self.assertRaises(self.m["Hold"]):
                f=Fake(mount=MOUNT*2 if mode=="duplicate" else MOUNT.replace(b" / /sys",b" /hidden /sys") if mode=="wrong-root" else MOUNT)
                if mode=="wrong-filesystem": f.nodes["/sys/fs/cgroup"][1]=0
                if mode=="member-fd-other-mount": f.nodes[PATH][2]=70
                if mode=="memory-fd-other-mount": f.nodes[PATH+"/memory.max"][2]=70
                self.call(f)

    def test_cgroup_initial_namespace_requires_exact_magic_link_inode_type_and_id(self):
        p=f"/proc/{PID}/ns/cgroup"
        for change in ("link","fs","ino","nstype","id"):
            with self.subTest(change=change),self.assertRaises(self.m["Hold"]):
                f=Fake()
                if change=="link": f.links[p]="cgroup:[4026532000]"
                if change=="fs": f.nodes[p][1]=PROC
                if change=="ino": f.nodes[p][4]=4026532000
                if change=="nstype": f.ns_type=1
                if change=="id": f.ns_id=6
                self.call(f)

    def test_missing_or_bad_nonroot_controllers_and_host_fields_hold(self):
        for mode in ("missing","bad-max","bad-current","bad-host","duplicate-host"):
            with self.subTest(mode=mode),self.assertRaises(self.m["Hold"]):
                f=Fake(host=b"MemAvailable: not available\n" if mode=="bad-host" else HOST+HOST if mode=="duplicate-host" else HOST)
                if mode=="missing": del f.nodes["/sys/fs/cgroup/parent/memory.current"]
                if mode=="bad-max": f.nodes[PATH+"/memory.max"][3]=b"max   \n"
                if mode=="bad-current": f.nodes[PATH+"/memory.current"][3]=b"max\n"
                self.call(f)

    def test_changed_ancestry_mount_namespace_or_limit_between_samples_holds(self):
        for change in ("inode","limit","group","mount","proc"):
            with self.subTest(change=change),self.assertRaises(self.m["Hold"]):
                a=Fake()
                b=Fake(membership=b"0::/parent\n" if change=="group" else b"0::/parent/leaf\n",
                       pmax=b"2147483648\n" if change=="limit" else b"1073741824\n")
                if change=="inode": b.nodes[PATH][4]+=7
                if change=="mount": b.nodes[f"/proc/{PID}/mountinfo"][3]=MOUNT.replace(b"rw,nosuid",b"ro,nosuid")
                if change=="proc": b.nodes[f"/proc/{PID}"][4]+=8
                self.call(a,b)

    def test_reads_over_bounds_hold(self):
        for attr in ("mount","host","membership"):
            with self.subTest(attr=attr),self.assertRaises(self.m["Hold"]):
                self.call(Fake(**{attr:b"a"*530000}))

    def test_deadline_blocks_second_sample_before_status(self):
        # Synthetic clock advances past the deadline during the first read.
        f=Fake()
        counter=iter([0,0,0,0,0,7,7,7,7,7,7])
        deadline=self.m["deadline"](lambda:next(counter))
        with self.assertRaises(self.m["Hold"]):
            self.m["snapshot"](f,deadline)
        self.assertGreater(f.close_count,0)
        self.assertLess(f.close_count,8)

    def test_noncanonical_mountinfo_keeps_mount_gates_closed(self):
        variants = (MOUNT.replace(b" - ", b"  - "), MOUNT.replace(b"rw,nosuid",b"rw,\tnosuid"),
                    MOUNT.replace(b"cgroup rw",b"cgroup\r rw"))
        for mount in variants:
            with self.subTest(mount=mount),self.assertRaises(self.m["Hold"]):
                self.call(Fake(mount=mount))

    def test_movement_inside_sample_is_held(self):
        f=Fake()
        exact=f.read
        seen=[]
        def changed(fd, limit, guard=lambda:None):
            if fd.endswith("/cgroup"):
                seen.append(fd)
                if len(seen)==2:
                    return b"0::/changed\n"
            return exact(fd,limit,guard)
        f.read=changed
        with self.assertRaises(self.m["Hold"]):
            self.m["snapshot"](f,lambda:None)

    def test_kernel_bounded_read_does_not_consume_after_deadline(self):
        k=object.__new__(self.m["Linux"])
        checkpoints=iter([0,0,8])
        guard=self.m["deadline"](lambda:next(checkpoints))
        with patch.object(self.m["os"],"read",return_value=b"x") as r:
            try:
                with self.assertRaises(self.m["Hold"]):
                    k.read(1,12,guard)
            finally:
                self.assertLessEqual(r.call_count,1)

    def test_linux_abi_requires_statx_mount_mask_and_ns_ioctls(self):
        k=object.__new__(self.m["Linux"])
        def statx(fd, path, flags, mask, out):
            self.assertEqual((fd,path,flags,mask),(19,b"",0x1000,0x1000))
            out[0]=0x1000
            out[18]=4192
            return 0
        k.statx=statx
        self.assertEqual(k.mount_id(19),4192)
        def missing_mask(fd,path,flags,mask,out):
            out[18]=4192
            return 0
        k.statx=missing_mask
        with self.assertRaises(self.m["Hold"]):
            k.mount_id(19)
        def ioctl(fd,request,*rest):
            self.assertEqual(fd,19)
            if request==0xB703:
                self.assertFalse(rest)
                return 0x02000000
            self.assertEqual(request,0x8008B70D)
            self.assertIs(rest[1],True)
            rest[0][:]=(5).to_bytes(8,"little")
            return 0
        with patch.object(self.m["fcntl"],"ioctl",side_effect=ioctl):
            self.assertEqual(k.namespace_type(19),0x02000000)
            self.assertEqual(k.namespace_id(19),5)

    def test_linux_flags_follow_only_the_known_namespace_magic_link(self):
        k=object.__new__(self.m["Linux"])
        with patch.object(self.m["os"],"open",return_value=9) as opened:
            self.assertEqual(k.open("leaf",57,directory=True),9)
            self.assertTrue(opened.call_args.args[1]&os.O_NOFOLLOW)
            self.assertTrue(opened.call_args.args[1]&os.O_DIRECTORY)
            self.assertEqual(opened.call_args.kwargs,{"dir_fd":57})
            self.assertEqual(k.open("cgroup",21,follow_ns=True),9)
            self.assertFalse(opened.call_args.args[1]&os.O_NOFOLLOW)
            with self.assertRaises(self.m["Hold"]):
                k.open("mem",21,follow_ns=True)
            self.assertEqual(opened.call_count,2)

    def test_labels_exactly_one_and_never_raw_failure(self):
        outcomes=[(Fake(), "memory_below_6gib_indicators_only", 4),
                  (Fake(pmax=b"max\n"), "memory_at_least_6gib_indicators_only",0),
                  (Fake(pmax=b"8589934592\n",pcurrent=b"2147483648\n"),"memory_at_least_6gib_indicators_only",0),
                  (Fake(pmax=b"8589934592\n",pcurrent=b"2147483649\n"),"memory_below_6gib_indicators_only",4),
                  (Fake(host=b"raw-private-path /tmp/private\n"),"memory_observation_held",3)]
        for f,want,code in outcomes:
            with patch.dict(self.m,{"supported":lambda:True,"Linux":lambda:f}), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(self.m["main"](), code)
                self.assertEqual(out.getvalue(),want+"\n")
        with patch.dict(self.m,{"supported":lambda:False,"Linux":lambda: self.fail("unexpected adapter")}),redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.m["main"](),2)
            self.assertEqual(out.getvalue(),"unsupported_runner\n")

if __name__=="__main__":
    unittest.main()
