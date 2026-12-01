# -*- coding: utf-8 -*-
"""Update PyMole extension from GitHub and reload pyRevit."""

import os
import subprocess
from pyrevit import forms
from pyrevit.loader import sessionmgr


def get_extension_root():
    """Return the PyMole.extension root folder."""
    # .../PyMole.extension/PyMole.tab/System.panel/Update PyMole.pushbutton/script.py
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "..", ".."))


def run_git(ext_dir, args):
    """Run a git command inside ext_dir and return (returncode, stdout, stderr)."""
    cmd = ["git", "-C", ext_dir] + args
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        startupinfo=startupinfo,
    )
    out, err = proc.communicate()
    if isinstance(out, bytes):
        out = out.decode("utf-8", errors="replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", errors="replace")
    return proc.returncode, out.strip(), err.strip()


def main():
    ext_dir = get_extension_root()
    git_dir = os.path.join(ext_dir, ".git")

    if not os.path.isdir(git_dir):
        forms.alert(
            u"ยังไม่ได้เชื่อมต่อ Git Repository ในโฟลเดอร์ PyMole.extension\n"
            u"(Git repository is not initialized yet.)\n\n"
            u"Path:\n{}\n\n"
            u"ขั้นตอนเชื่อมต่อ GitHub:\n"
            u"1. เปิด Terminal ในโฟลเดอร์ข้างต้น\n"
            u"2. รันคำสั่ง: git init && git remote add origin <GitHub_Repo_URL>\n"
            u"3. Push ขึ้น GitHub แล้วกลับมาใช้งานปุ่ม Update นี้ได้เลย".format(ext_dir),
            title="Update PyMole",
        )
        return

    rc, remote_out, remote_err = run_git(ext_dir, ["remote", "get-url", "origin"])
    if rc != 0 or not remote_out:
        forms.alert(
            u"พบ Git Repository แล้ว แต่ยังไม่ได้ตั้งค่า Remote 'origin' (GitHub URL)\n"
            u"(No 'origin' remote configured.)\n\n"
            u"กรุณารันคำสั่ง: git remote add origin <GitHub_Repo_URL>",
            title="Update PyMole",
        )
        return

    rc_pull, pull_out, pull_err = run_git(ext_dir, ["pull", "--ff-only"])
    if rc_pull != 0:
        forms.alert(
            u"อัปเดตไม่สำเร็จ (git pull failed):\n\n{}\n{}".format(pull_out, pull_err),
            title="Update PyMole - Error",
        )
        return

    _, log_out, _ = run_git(ext_dir, ["log", "-n", "3", "--oneline"])
    msg = (
        u"อัปเดต PyMole จาก GitHub เรียบร้อยแล้ว!\n"
        u"Remote: {}\n\n"
        u"ผลลัพธ์ (git pull):\n{}\n\n"
        u"Latest commits:\n{}\n\n"
        u"ต้องการ Reload pyRevit ทันทีหรือไม่?"
    ).format(remote_out, pull_out, log_out)

    if forms.alert(msg, yes=True, no=True, title="Update PyMole"):
        sessionmgr.load_session()


if __name__ == "__main__":
    main()
