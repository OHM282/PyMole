# -*- coding: utf-8 -*-
"""Update PyMole extension from GitHub (supports both Git and direct ZIP download) and reload pyRevit."""

import os
import shutil
import subprocess
import tempfile

import clr
clr.AddReference("System")
clr.AddReference("System.IO.Compression.FileSystem")
from System.Net import WebClient, ServicePointManager, SecurityProtocolType
from System.IO.Compression import ZipFile

from pyrevit import forms
from pyrevit.loader import sessionmgr

GITHUB_ZIP_URL = "https://github.com/OHM282/PyMole/archive/refs/heads/main.zip"
GITHUB_REPO_URL = "https://github.com/OHM282/PyMole.git"


def get_extension_root():
    """Return the PyMole.extension root folder."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "..", ".."))


def find_git_exe():
    """Find git.exe on PATH or standard Windows install locations."""
    candidates = ["git"]
    for env_var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base = os.environ.get(env_var, "")
        if base:
            candidates.append(os.path.join(base, "Git", "cmd", "git.exe"))
            candidates.append(os.path.join(base, "Programs", "Git", "cmd", "git.exe"))

    for cand in candidates:
        if cand == "git":
            for p in os.environ.get("PATH", "").split(os.pathsep):
                full = os.path.join(p.strip('"'), "git.exe")
                if os.path.isfile(full):
                    return full
        elif os.path.isfile(cand):
            return cand
    return None


def run_git(git_exe, ext_dir, args):
    """Run a git command inside ext_dir and return (returncode, stdout, stderr)."""
    cmd = [git_exe, "-C", ext_dir] + args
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


def copy_tree_overwrite(src_dir, dst_dir):
    """Recursively copy files from src_dir into dst_dir, overwriting existing files."""
    for root, dirs, files in os.walk(src_dir):
        rel = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel == "." else os.path.join(dst_dir, rel)
        if not os.path.isdir(target_root):
            os.makedirs(target_root)
        for fname in files:
            src_file = os.path.join(root, fname)
            dst_file = os.path.join(target_root, fname)
            shutil.copy2(src_file, dst_file)


def remove_obsolete_buttons(src_tab, dst_tab):
    """Remove old renamed/deleted .pushbutton folders from dst_tab that no longer exist in src_tab."""
    if not os.path.isdir(src_tab) or not os.path.isdir(dst_tab):
        return
    for root, dirs, _ in os.walk(dst_tab):
        for d in list(dirs):
            if d.endswith(".pushbutton"):
                dst_btn = os.path.join(root, d)
                rel = os.path.relpath(dst_btn, dst_tab)
                src_btn = os.path.join(src_tab, rel)
                if not os.path.isdir(src_btn):
                    shutil.rmtree(dst_btn, ignore_errors=True)
                    dirs.remove(d)


def update_via_zip(ext_dir):
    """Download latest main branch ZIP from GitHub and update ext_dir without requiring Git."""
    ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12
    tmp_dir = tempfile.mkdtemp(prefix="pymole_update_")
    zip_path = os.path.join(tmp_dir, "PyMole-main.zip")
    extract_dir = os.path.join(tmp_dir, "extracted")
    try:
        client = WebClient()
        client.Headers.Add("User-Agent", "PyMole-Updater")
        client.DownloadFile(GITHUB_ZIP_URL, zip_path)
        ZipFile.ExtractToDirectory(zip_path, extract_dir)

        entries = os.listdir(extract_dir)
        if not entries:
            raise Exception("Downloaded ZIP archive is empty.")
        repo_root = os.path.join(extract_dir, entries[0])
        copy_tree_overwrite(repo_root, ext_dir)
        remove_obsolete_buttons(
            os.path.join(repo_root, "PyMole.tab"),
            os.path.join(ext_dir, "PyMole.tab"),
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    ext_dir = get_extension_root()
    git_dir = os.path.join(ext_dir, ".git")
    git_exe = find_git_exe()

    if git_exe and os.path.isdir(git_dir):
        rc, remote_out, _ = run_git(git_exe, ext_dir, ["remote", "get-url", "origin"])
        if rc == 0 and remote_out:
            rc_pull, pull_out, pull_err = run_git(git_exe, ext_dir, ["pull", "--ff-only"])
            if rc_pull == 0:
                _, log_out, _ = run_git(git_exe, ext_dir, ["log", "-n", "3", "--oneline"])
                msg = (
                    u"อัปเดต PyMole จาก GitHub (Git) เรียบร้อยแล้ว!\n"
                    u"Remote: {}\n\n"
                    u"ผลลัพธ์ (git pull):\n{}\n\n"
                    u"Latest commits:\n{}\n\n"
                    u"หมายเหตุ: หากมีการเปลี่ยนไอคอนหรือเพิ่ม/ลบปุ่ม แนะนำให้ปิดแล้วเปิด Revit ใหม่ (Restart Revit)\n"
                    u"ต้องการ Reload pyRevit ตอนนี้เลยหรือไม่?"
                ).format(remote_out, pull_out, log_out)
                if forms.alert(msg, yes=True, no=True, title="Update PyMole"):
                    sessionmgr.load_session()
                return
            else:
                forms.alert(
                    u"อัปเดตผ่าน Git ไม่สำเร็จ:\n{}\n{}\n\n"
                    u"ระบบจะลองดาวน์โหลดอัปเดตแบบ ZIP จาก GitHub แทน".format(pull_out, pull_err),
                    title="Update PyMole",
                )

    try:
        update_via_zip(ext_dir)
        msg = (
            u"ดาวน์โหลดและอัปเดต PyMole จาก GitHub เรียบร้อยแล้ว!\n"
            u"Source: {}\n\n"
            u"หมายเหตุ: หากมีการเปลี่ยนไอคอนหรือเพิ่ม/ลบปุ่ม แนะนำให้ปิดแล้วเปิด Revit ใหม่ (Restart Revit)\n"
            u"ต้องการ Reload pyRevit ตอนนี้เลยหรือไม่?"
        ).format(GITHUB_REPO_URL)
        if forms.alert(msg, yes=True, no=True, title="Update PyMole"):
            sessionmgr.load_session()
    except Exception as ex:
        forms.alert(
            u"อัปเดตไม่สำเร็จ:\n{}\n\n"
            u"กรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ต หรือสิทธิ์เข้าถึง GitHub".format(str(ex)),
            title="Update PyMole - Error",
        )


if __name__ == "__main__":
    main()
