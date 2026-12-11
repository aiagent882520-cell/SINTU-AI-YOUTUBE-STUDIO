#!/usr/bin/env python3
"""Export tracked SINTU source into a PDF, ZIP, manifest, status and checksums."""
from __future__ import annotations
import argparse, hashlib, re, subprocess, sys, zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py",".pyi",".js",".jsx",".ts",".tsx",".html",".htm",".css",".sh",".bash",".yml",".yaml",".toml",".json",".gradle",".kt",".java",".xml",".properties",".ini",".cfg",".md",".txt",".sql",".graphql",".proto",".bat",".ps1",".mk",".conf",".service",".svg"}
TEXT_NAMES = {"Dockerfile","Makefile","Procfile",".gitignore",".dockerignore",".gitattributes","LICENSE","NOTICE"}
EXCLUDED_DIRS = {".git",".venv","venv","node_modules","__pycache__",".pytest_cache",".mypy_cache",".ruff_cache",".gradle",".idea",".vscode","dist","build","coverage"}
EXCLUDED_NAMES = {".env",".env.local",".env.production","secrets.json","production_runtime.sqlite3","sintu_termux_bridge.sqlite3"}
EXCLUDED_SUFFIXES = {".db",".sqlite",".sqlite3",".mp4",".mkv",".mov",".webm",".mp3",".wav",".ogg",".flac",".onnx",".pt",".pth",".safetensors",".ckpt",".bin",".apk",".aab",".jpg",".jpeg",".png",".webp",".gif",".pdf",".zip",".gz",".tar",".7z",".pyc",".so",".dll",".dylib",".class"}
PRIVATE_MARKERS = ("-----BEGIN PRIVATE KEY-----","-----BEGIN RSA PRIVATE KEY-----","-----BEGIN OPENSSH PRIVATE KEY-----")
SECRET_ASSIGNMENT = re.compile(r"""(?i)^\s*[A-Z0-9_]*(?:API_KEY|CLIENT_SECRET|PASSWORD|AUTH_TOKEN|ACCESS_TOKEN|SECRET_KEY)[A-Z0-9_]*\s*=\s*(['"]).+\1\s*$""")

def git(root, *args):
    p = subprocess.run(["git","-C",str(root),*args],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode: raise RuntimeError(p.stderr.strip() or "Git command failed")
    return p.stdout

def eligible(name):
    p = PurePosixPath(name)
    return not (p.name in EXCLUDED_NAMES or p.name.startswith(".env") or any(x in EXCLUDED_DIRS for x in p.parts) or p.suffix.lower() in EXCLUDED_SUFFIXES) and (p.name in TEXT_NAMES or p.suffix.lower() in TEXT_SUFFIXES)

def redact(source):
    return "\n".join("# [REDACTED: possible hard-coded secret]" if SECRET_ASSIGNMENT.match(line) else line for line in source.splitlines())

def collect(root):
    included, omitted = [], []
    for name in git(root,"ls-files","-z").split("\0"):
        if not name or not eligible(name): continue
        path = root / name
        try:
            if path.is_symlink() or not path.is_file():
                omitted.append(name + ": not a regular file"); continue
            data = path.read_bytes(); source = data.decode("utf-8")
            if "\0" in source or any(line.lstrip().startswith(m) for line in source.splitlines() for m in PRIVATE_MARKERS):
                omitted.append(name + ": binary or private-key marker"); continue
            included.append((name,data))
        except (OSError,UnicodeDecodeError) as exc:
            omitted.append(name + ": unreadable (" + type(exc).__name__ + ")")
    return sorted(included), sorted(omitted)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""): h.update(block)
    return h.hexdigest()

def build_pdf(destination, files, metadata):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Preformatted, Table, TableStyle
    except ImportError as exc:
        raise RuntimeError("Install ReportLab with python -m pip install reportlab") from exc
    styles = getSampleStyleSheet()
    code = ParagraphStyle("SintuCode",fontName="Courier",fontSize=5.5,leading=6.7,textColor=colors.HexColor("#17212b"))
    path_style = ParagraphStyle("SintuPath",parent=styles["Heading2"],fontSize=9,leading=11,textColor=colors.HexColor("#174a6e"),wordWrap="CJK")
    small = ParagraphStyle("SintuMeta",parent=styles["BodyText"],fontSize=8,leading=11)
    story = [Spacer(1,20*mm),Paragraph("SINTU AI YOUTUBE STUDIO",styles["Title"]),Paragraph("COMPLETE CHECKOUT SOURCE EXPORT",styles["Heading1"]),Paragraph(metadata.replace("&","&amp;").replace("<","&lt;"),small),Paragraph("Eligible tracked text files: "+str(len(files)),small),Spacer(1,5*mm),Paragraph("Source snapshot only; this PDF does not prove feature completion. Secrets, databases, media, model weights and build outputs are excluded.",small),PageBreak(),Paragraph("SOURCE FILE INDEX",styles["Heading1"])]
    rows = [["No.","Repository path"]]
    for i,(name,_) in enumerate(files,1): rows.append([str(i),name.replace("&","&amp;").replace("<","&lt;")])
    table = Table(rows,colWidths=[14*mm,245*mm],repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#243447")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),6.5),("VALIGN",(0,0),(-1,-1),"TOP"),("GRID",(0,0),(-1,-1),0.25,colors.HexColor("#ccd3da"))]))
    story.extend([table,PageBreak(),Paragraph("SOURCE CODE",styles["Heading1"])])
    for i,(name,raw) in enumerate(files,1):
        safe = name.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
        story.extend([Paragraph(str(i)+". "+safe,path_style),Preformatted(redact(raw.decode("utf-8")),code),Spacer(1,3*mm)])
    def footer(canvas,doc):
        canvas.saveState(); canvas.setFont("Helvetica",6); canvas.setFillColor(colors.grey)
        canvas.drawString(10*mm,6*mm,"SINTU source snapshot — feature status not certified")
        canvas.drawRightString(landscape(A4)[0]-10*mm,6*mm,"Page "+str(doc.page)); canvas.restoreState()
    doc = SimpleDocTemplate(str(destination),pagesize=landscape(A4),rightMargin=10*mm,leftMargin=10*mm,topMargin=10*mm,bottomMargin=12*mm,title="SINTU Complete Checkout Source Export",author="SINTU AI YOUTUBE STUDIO")
    doc.build(story,onFirstPage=footer,onLaterPages=footer)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root",type=Path,default=DEFAULT_ROOT)
    parser.add_argument("--out-dir",type=Path,default=DEFAULT_ROOT/"dist_sintu")
    parser.add_argument("--run-tests",action="store_true")
    args = parser.parse_args(); root = args.repo_root.expanduser().resolve()
    out = args.out_dir.expanduser()
    if not out.is_absolute(): out = root/out
    out.mkdir(parents=True,exist_ok=True)
    try:
        commit = git(root,"rev-parse","HEAD").strip()
        branch = git(root,"branch","--show-current").strip() or "(detached HEAD)"
        files,omitted = collect(root)
        if not files: raise RuntimeError("No eligible tracked UTF-8 source files found.")
        generated = datetime.now(timezone.utc).isoformat()
        manifest = out/"SOURCE_FILE_MANIFEST.txt"
        lines = ["SINTU SOURCE FILE MANIFEST","Branch: "+branch,"Commit: "+commit,"Generated UTC: "+generated,"Included files: "+str(len(files)),"Omitted files: "+str(len(omitted)),""]
        lines.extend(hashlib.sha256(data).hexdigest()+"  "+name for name,data in files)
        manifest.write_text("\n".join(lines)+"\n",encoding="utf-8")
        feature_names = ["AI Master Brain and agents","AI Flow Studio and motion","Cinematic image generation and ComfyUI","Video rendering and media QA","Script, research and fact-checking","Voice Director and Hindi TTS","YouTube OAuth and publishing","Earnings and monetization","Analytics and reporting","Owner/Admin/User authorization","Android, PWA and website runtime","Security, backup and recovery","Termux workers and automation","Creator growth and marketing","End-to-end production pipeline"]
        status = out/"FEATURE_IMPLEMENTATION_STATUS.md"
        status.write_text("# Feature implementation status\n\nThis export does not infer working status from filenames or documentation. All items remain NOT VERIFIED until reviewed and runtime-tested.\n\n"+"\n".join("- "+x+": NOT VERIFIED" for x in feature_names)+"\n",encoding="utf-8")
        evidence = ["# Test evidence","","Generated UTC: "+generated]
        if args.run_tests:
            result = subprocess.run([sys.executable,"-m","pytest","-q"],cwd=root,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            evidence += ["","Command: python -m pytest -q","Exit code: "+str(result.returncode),"", "TEST OUTPUT:",result.stdout[-50000:]]
        else: evidence += ["","Tests were NOT run. Use --run-tests to execute pytest and record output."]
        test_file = out/"TEST_EVIDENCE.md"; test_file.write_text("\n".join(evidence)+"\n",encoding="utf-8")
        pdf = out/"SINTU_COMPLETE_A_TO_Z_SOURCE_CODE.pdf"
        build_pdf(pdf,files,"Branch: "+branch+" | Commit: "+commit+" | Generated UTC: "+generated)
        archive = out/"SINTU_COMPLETE_SOURCE.zip"
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED) as z:
            for name,data in files: z.writestr(name,data)
            for item in (manifest,status,test_file,pdf): z.write(item,item.name)
        outputs = [pdf,archive,manifest,status,test_file]
        if omitted:
            omit_file = out/"OMITTED_FILES.txt"; omit_file.write_text("\n".join(omitted)+"\n",encoding="utf-8"); outputs.append(omit_file)
        sums = out/"SHA256SUMS.txt"
        sums.write_text("\n".join(digest(p)+"  "+p.name for p in outputs)+"\n",encoding="utf-8")
        print("Branch:",branch); print("Commit:",commit); print("Included tracked text files:",len(files)); print("Omitted files:",len(omitted)); print("Output directory:",out)
        for p in outputs+[sums]: print(p.name+":",p.stat().st_size,"bytes")
        print("Feature completion: NOT VERIFIED")
        return 0
    except (RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print("ERROR:",exc,file=sys.stderr); return 2

if __name__ == "__main__":
    raise SystemExit(main())
