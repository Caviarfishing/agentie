"""Montajul profesional: din bucăți de video și poze face un clip vertical 1080×1920 cu
slow-motion, mișcare de cameră (push-in / punch-in), tranziții cu sunet (whoosh), culori corectate,
texte și subtitrări animate (cuvânt cu cuvânt), bară de progres și final cu îndemn."""
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from ..config import FONT_BOLD, FONT_SEMI, TMP  # noqa: F401  (FONT_SEMI păstrat pentru compatibilitate)

W, H, FPS = 1080, 1920, 30
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
# tranzițiile folosite pe rând între tăieturi (ffmpeg xfade)
TRANS_CYCLE = ["smoothleft", "zoomin", "slideup", "circleopen", "smoothright", "fade"]


@dataclass
class Part:
    src: str                 # cale video sau imagine
    start: float = 0.0       # pentru video
    end: float = 0.0         # pentru video
    dur: float = 3.0         # pentru imagine
    zoom: float = 1.0        # punch-in fix (1.0 = fără)
    push: float = 0.06       # mișcare lentă de cameră pe durata bucății (0 = fără)
    kenburns: str = "in"     # pentru imagine: in | out
    text: str = ""           # text mare animat pe durata bucății (fraze, date)
    speed: float = 1.0       # 0.5 = slow-motion (curat din video 60 fps)
    trans: str = "auto"      # tranziția spre această bucată: auto | cut | fadewhite | zoomin | ...
    mute: bool = False
    td: float = 0.3          # durata tranziției spre această bucată
    frame: str = "normal"    # normal | macro | larg | reactie | split
    shake: bool = False      # imagine care se zguduie (stil Acțiune)
    freeze: float = 0.0      # secunde de imagine înghețată la final (stil Comedy)
    speed_audio: bool = True # False = fără sunetul original (ex. slow-motion emoțional)
    fx: float = 0.5          # punctul de interes (0-1): zoom-ul merge spre el (peștele, bila, mâinile)
    fy: float = 0.5

    @property
    def is_image(self) -> bool:
        return self.src.lower().endswith(IMG_EXT)

    @property
    def length(self) -> float:
        x = self.dur if self.is_image else (self.end - self.start) / self.speed + self.freeze
        return max(2, round(x * FPS)) / FPS   # număr întreg de cadre: tranzițiile cad exact


@dataclass
class Edit:
    parts: list[Part]
    hook: str
    cta: str
    brand_tag: str = ""
    accent: str = "#E9B949"
    hook_secs: float = 2.8
    subtitles: list = field(default_factory=list)   # [(t0, t1, text)] sau [(t0, t1, [(w0, w1, cuvânt), ...])]
    music: str = ""
    mood: str = ""           # atmosfera sonoră: linistit | suspans | epic | vesel | fara ("" = fără)
    grade: bool = True
    look: str = "auto"       # auto | natural | cald | rece | vintage | albnegru | hdr
    letterbox: bool = False  # benzi negre de film (Cinematic)
    text_style: str = "box"  # box | cinema | comedy | doc
    sfx: list = field(default_factory=list)  # [(t, "whoosh"|"boing"|"impact")]
    text_sfx: bool = True    # „swish” când apare textul
    title: str = ""          # titlu mare (colaj recap)
    title_at: float = 0.0
    whoosh: bool = True


def _td(p: Part) -> float:
    return 2 / FPS if p.trans == "cut" else max(2, round(p.td * FPS)) / FPS


LOOKS = {
    "auto": "eq=contrast=1.08:saturation=1.25:gamma=0.97,unsharp=5:5:0.55,vignette=angle=PI/5",
    "natural": "eq=contrast=1.04:saturation=1.08,unsharp=5:5:0.4",
    "cald": "eq=contrast=1.08:saturation=1.2,colorbalance=rs=0.07:gs=0.02:bs=-0.07:rm=0.05:bm=-0.05,unsharp=5:5:0.5,vignette=angle=PI/5",
    "rece": "eq=contrast=1.08:saturation=1.1,colorbalance=rs=-0.05:bs=0.08:bm=0.05,unsharp=5:5:0.5",
    "vintage": "curves=preset=vintage,eq=saturation=0.85,noise=alls=10:allf=t,vignette=angle=PI/4",
    "albnegru": "hue=s=0,eq=contrast=1.25:gamma=0.95,unsharp=5:5:0.6,vignette=angle=PI/4",
    "hdr": "eq=contrast=1.14:saturation=1.45:gamma=0.95,unsharp=7:7:0.9,vignette=angle=PI/6",
}


def _frame_chain(p: Part, L: float) -> str:
    """Tipul de cadru: cum se încadrează imaginea în formatul vertical."""
    base = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    z0, push = p.zoom, p.push
    fx, fy = min(1.0, max(0.0, p.fx)), min(1.0, max(0.0, p.fy))
    y = f"(ih-oh)*{fy:.3f}"
    if p.frame == "macro":        # detaliu: zoom strâns, claritate mărită
        z0, push = max(z0, 1.7), max(push, 0.08)
    elif p.frame == "reactie":    # prim-plan: zoom pe treimea de sus (fața)
        z0, y = max(z0, 1.45), "(ih-oh)*0.28"
    mv = ""
    if push or z0 != 1.0:
        mv = (f",scale=w='trunc({W}*{z0}*(1+{push}*t/{L:.3f})/2)*2':h='trunc({H}*{z0}*(1+{push}*t/{L:.3f})/2)*2'"
              f":eval=frame,crop={W}:{H}:x='(iw-ow)*{fx:.3f}':y='{y}'")
    if p.frame == "macro":
        mv += ",unsharp=7:7:1.2,vignette=angle=PI/3"
    if p.shake:
        mv += (f",scale={int(W * 1.08)}:{int(H * 1.08)},crop={W}:{H}:x='(iw-ow)/2+(iw-ow)/2*sin(t*47)':"
               f"y='(ih-oh)/2+(ih-oh)/2*cos(t*53)'")
    return base + mv


def timeline(parts: list[Part]) -> tuple[list[tuple[float, float]], float]:
    """Începutul și sfârșitul fiecărei bucăți în clipul final (tranzițiile se suprapun)."""
    out, t = [], 0.0
    for i, p in enumerate(parts):
        if i:
            t -= _td(p)
        out.append((t, t + p.length))
        t += p.length
    return out, t


def _has_audio(path: str) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", path], capture_output=True, text=True)
    return bool(r.stdout.strip())


def _fp(p: str) -> str:
    """Cale sigură în filtrele ffmpeg, și pe Windows (I:\\... → I\\:/...)."""
    return str(p).replace("\\", "/").replace(":", r"\:")


def _hex(c: str) -> str:
    return "0x" + c.lstrip("#")


def _ass_color(hexc: str, alpha: str = "00") -> str:
    a = hexc.lstrip("#")
    return f"&H{alpha}{a[4:6]}{a[2:4]}{a[0:2]}"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(s: str) -> str:
    return s.replace("{", "(").replace("}", ")").replace("\n", r"\N")


def _wrap(text: str, width: int) -> str:
    import textwrap
    return r"\N".join(textwrap.wrap(text, width=width, break_long_words=False)) or " "


def _ass(edit: Edit, tl, total: float, path: str):
    acc = _ass_color(edit.accent)
    navy = "&H002E1A0B"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # hook: text bleumarin pe bandă aurie, intră cu „pop”
        f"Style: Hook,Inter Black,84,{navy},{navy},{acc},&H64000000,0,0,0,0,100,100,0,0,3,22,0,8,80,80,300,1",
        f"Style: Big,Inter Black,88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,6,4,5,90,90,0,1",
        f"Style: Sub,Inter Black,76,&H00FFFFFF,{acc},&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,7,3,2,80,80,560,1",
        f"Style: Tag,Inter,34,&H30FFFFFF,&H30FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,0,2,7,48,48,86,1",
        f"Style: Cta,Inter Black,74,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,0,4,5,90,90,0,1",
        # cinematic: litere rare, fără bandă, apar lent
        f"Style: HookCine,Inter Black,64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,0,0,0,0,100,100,9,0,1,0,3,2,80,80,330,1",
        # comedy: galben, contur gros, se clatină
        f"Style: HookCom,Inter Black,96,&H0000E5FF,&H0000E5FF,&H00000000,&H78000000,0,0,0,0,100,100,0,0,1,9,5,8,70,70,280,1",
        # documentar: bandă jos, stânga
        f"Style: HookDoc,Inter Black,58,&H00FFFFFF,&H00FFFFFF,{acc},&H64000000,0,0,0,0,100,100,1,0,3,18,0,1,70,70,420,1",
        # titlu de final în colaj (slam)
        f"Style: Title,Inter Black,132,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,0,0,0,0,100,100,6,0,1,8,6,5,60,60,0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    pop = r"{\fscx70\fscy70\t(0,160,\fscx108\fscy108)\t(160,260,\fscx100\fscy100)}"
    cta_len = (1.6 if total < 12 else 2.4) if edit.cta else 0.0
    hook_end = min(edit.hook_secs, total - cta_len - 0.1)
    if edit.brand_tag:
        lines.append(f"Dialogue: 0,{_ts(0)},{_ts(total - cta_len)},Tag,,0,0,0,,{_esc(edit.brand_tag)}")
    ts_ = edit.text_style
    if ts_ == "cinema":
        hk = f"Dialogue: 2,{_ts(0.3)},{_ts(hook_end)},HookCine,,0,0,0,,{{\\fad(500,300)\\fsp20\\t(0,900,\\fsp9)}}{_wrap(_esc(edit.hook).upper(), 22)}"
    elif ts_ == "comedy":
        hk = (f"Dialogue: 2,{_ts(0.05)},{_ts(hook_end)},HookCom,,0,0,0,,{{\\frz-6\\t(0,120,\\frz5)\\t(120,240,\\frz-3)\\t(240,360,\\frz0)}}"
              f"{pop}{_wrap(_esc(edit.hook).upper(), 16)}")
    elif ts_ == "doc":
        hk = f"Dialogue: 2,{_ts(0.2)},{_ts(hook_end)},HookDoc,,0,0,0,,{{\\fad(300,200)}}{_wrap(_esc(edit.hook), 26)}"
    else:
        hk = f"Dialogue: 2,{_ts(0.05)},{_ts(hook_end)},Hook,,0,0,0,,{{\\fad(0,180)}}{pop}{_wrap(_esc(edit.hook), 18)}"
    if edit.hook:
        lines.append(hk)
    if edit.title:  # titlul „slam” pe imaginea înghețată de la final (colaj recap)
        a, b = edit.title_at, min(total - cta_len, edit.title_at + 3.0)
        slam = r"{\fscx260\fscy260\alpha&HFF&\t(0,140,\fscx100\fscy100\alpha&H00&)\t(140,220,\fscx106\fscy106)\t(220,320,\fscx100\fscy100)}"
        lines.append(f"Dialogue: 4,{_ts(a)},{_ts(b)},Title,,0,0,0,,{slam}{_wrap(_esc(edit.title).upper(), 12)}")
    for (a, b), p in zip(tl, edit.parts):
        if p.text:
            # textul intră glisând din lateral, cu un mic „swish” sonor
            side = -300 if int(a * 10) % 2 == 0 else W + 300
            slide = f"{{\\move({side},{H // 2},{W // 2},{H // 2},0,220)\\fad(0,150)}}"
            lines.append(f"Dialogue: 1,{_ts(a + 0.15)},{_ts(b - 0.1)},Big,,0,0,0,,{slide}{_wrap(_esc(p.text), 18)}")
    for t0, t1, txt in edit.subtitles:
        if t0 < hook_end - 0.1 or t1 > total - cta_len:
            continue
        if isinstance(txt, list):  # karaoke: cuvântul spus se colorează în auriu
            body = "".join(f"{{\\kf{max(1, int((w1 - w0) * 100))}}}{_esc(w).upper()} " for w0, w1, w in txt)
        else:
            body = _esc(txt).upper()
        lines.append(f"Dialogue: 0,{_ts(t0)},{_ts(t1)},Sub,,0,0,0,,{{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}}{body}")
    if not edit.cta:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return hook_end, total
    title, _, link = edit.cta.partition(":")
    cs = total - cta_len
    cta = _wrap(_esc(title.strip()), 20)
    if link.strip():
        cta += r"\N{\fs46\c" + acc + "}" + _esc(link.strip())
    lines.append(f"Dialogue: 3,{_ts(cs + 0.1)},{_ts(total)},Cta,,0,0,0,,{{\\fad(250,0)}}{pop}{cta}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return hook_end, cs


# ---- atmosfere sonore generate (când nu ai pus muzica ta pe categoria respectivă) ----
MOODS = {
    # pad calm (la minor) cu respirație lentă + apă/vânt foarte încet
    "linistit": ("aevalsrc='(0.10*sin(2*PI*220*t)+0.07*sin(2*PI*261.63*t)+0.06*sin(2*PI*329.63*t)+0.05*sin(2*PI*110*t))"
                 "*(0.65+0.35*sin(2*PI*0.08*t))':s=48000:d={d}",
                 "lowpass=f=1800,aecho=0.8:0.85:60|120:0.35|0.25,volume=2.6"),
    # dronă gravă cu bătăi + puls de inimă care se accelerează
    "suspans": ("aevalsrc='0.22*sin(2*PI*55*t)+0.14*sin(2*PI*58.2*t)"
                "+0.55*sin(2*PI*52*t)*exp(-28*mod(t,0.85-0.25*t/{d}))':s=48000:d={d}",
                "lowpass=f=900,aecho=0.8:0.7:90:0.3"),
    # tobe (kick la 120 bpm, cu cădere de ton) + bas
    "epic": ("aevalsrc='0.9*sin(2*PI*(45+140*exp(-30*mod(t,0.5)))*mod(t,0.5))*exp(-7*mod(t,0.5))"
             "+0.18*sin(2*PI*41.2*t)+0.10*sin(2*PI*82.4*t)*(0.5+0.5*sin(2*PI*0.25*t))':s=48000:d={d}",
             "lowpass=f=2500,aecho=0.8:0.6:40:0.25"),
    # arpegiu jucăuș (do major) cu atac scurt
    "vesel": ("aevalsrc='0.28*sin(2*PI*261.63*pow(2,(4*eq(mod(floor(t*4),4),1)+7*eq(mod(floor(t*4),4),2)"
              "+12*eq(mod(floor(t*4),4),3))/12)*t)*exp(-7*mod(t,0.25))+0.08*sin(2*PI*130.8*t)':s=48000:d={d}",
              "lowpass=f=4000,aecho=0.8:0.5:30:0.2,volume=2.6"),
}


def _mood_bed(tmp: str, mood: str, total: float) -> str:
    from ..config import MUSIC
    own = list((MUSIC / mood).glob("*.mp3")) + list((MUSIC / mood).glob("*.m4a")) if (MUSIC / mood).exists() else []
    if own:   # piesele din biblioteca pe atmosfera asta (ale tale sau luate automat, gratuite)
        import random as _r
        return str(_r.choice(own))
    if os.environ.get("SYNTH_MUSIC") != "1":
        return ""   # sunetele generate sunau a pocnituri: fără muzică reală, rămâne sunetul original
    d = f"{total + 1:.2f}"
    src, af = MOODS[mood]
    p = os.path.join(tmp, f"mood_{mood}.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src.format(d=d), "-af",
                    f"{af},afade=t=in:d=1.2,afade=t=out:st={max(0.1, total - 1.2):.2f}:d=1.2,"
                    "aresample=48000,aformat=channel_layouts=stereo", p], check=True)
    return p


SFX = {
    "whoosh": ("anoisesrc=d=0.5:c=pink:a=0.5",
               "highpass=f=600,lowpass=f=6000,afade=t=in:d=0.28:curve=exp,afade=t=out:st=0.28:d=0.22,volume=0.22"),
    "boing": ("sine=f=180:d=0.55", "vibrato=f=9:d=0.9,afade=t=out:st=0.15:d=0.4,volume=0.8"),
    "impact": ("sine=f=48:d=0.7", "afade=t=out:st=0.03:d=0.65,volume=3.0,alimiter"),
    "swish": ("anoisesrc=d=0.32:c=pink:a=0.6",
              "highpass=f=1500,lowpass=f=8000,afade=t=in:d=0.12:curve=exp,afade=t=out:st=0.12:d=0.2,volume=0.18"),
    "riser": ("aevalsrc='0.4*sin(2*PI*(200+900*t*t)*t)*t+0.15*random(0)*t':s=48000:d=1.4",
              "highpass=f=150,afade=t=in:d=1.2:curve=exp,volume=0.7"),
}


def _sfx(tmp: str, kind: str) -> str:
    p = os.path.join(tmp, f"{kind}.wav")
    src, af = SFX[kind]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-af",
                    af + ",aresample=48000,aformat=channel_layouts=stereo", p], check=True)
    return p


PROGRESS = {"pct": 0.0, "stage": ""}   # cât la sută din montajul curent e gata (pentru bara din aplicație)


def _run_progress(cmd: list, total: float, tmp: str):
    """Rulează ffmpeg și actualizează PROGRESS din raportul lui de progres."""
    errf = open(os.path.join(tmp, "ffmpeg.err"), "w+")
    p = subprocess.Popen(cmd[:-1] + ["-progress", "pipe:1", "-nostats", cmd[-1]], stdout=subprocess.PIPE,
                         stderr=errf, text=True)
    PROGRESS.update(pct=0.0, stage="montaj")
    for line in p.stdout:
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                PROGRESS["pct"] = min(99.0, int(line.split("=")[1]) / 1e6 / max(total, 0.1) * 100)
            except ValueError:
                pass
    p.wait()
    errf.seek(0)
    err = errf.read()
    errf.close()
    PROGRESS.update(pct=100.0 if p.returncode == 0 else PROGRESS["pct"])
    return subprocess.CompletedProcess(cmd, p.returncode, "", err)


def render(edit: Edit, out: str, preset: str = "veryfast") -> dict:
    tmp = tempfile.mkdtemp(prefix="render_", dir=str(TMP))
    orig = list(edit.parts)
    try:
        r = _render(edit, out, preset, tmp)
        edit.parts = orig
        from dataclasses import asdict
        r["edit"] = asdict(edit)          # rețeta montajului: din ea se poate reface clipul cu alt text
        r["edit"]["music"] = "" if tmp in (edit.music or "") else edit.music
        return r
    finally:
        edit.parts = orig
        if not os.environ.get("RENDER_DEBUG"):
            shutil.rmtree(tmp, ignore_errors=True)


def _image_clip(p: Part, tmp: str, k: int) -> Part:
    """Poza → clip scurt cu mișcare de cameră (separat, ca graficul mare să lucreze doar cu clipuri video)."""
    from dataclasses import replace
    L = p.length
    n = int(L * FPS) + 2
    z = "min(zoom+0.0011,1.2)" if p.kenburns == "in" else "if(eq(on,0),1.2,max(zoom-0.0011,1.0))"
    dst = os.path.join(tmp, f"img{k}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", p.src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex",
                    f"[0:v]scale={int(W * 1.25)}:{int(H * 1.25)}:force_original_aspect_ratio=increase,crop={int(W * 1.25)}:{int(H * 1.25)},"
                    f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:fps={FPS},setsar=1,format=yuv420p[v]",
                    "-map", "[v]", "-map", "1:a", "-t", f"{L + 0.05:.3f}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
                    "-c:a", "aac", dst], check=True)
    return replace(p, src=dst, start=0.0, end=L, dur=0.0, kenburns="", zoom=1.0, push=0.0, speed=1.0,
                   frame="normal", shake=False, mute=True)


def proxy(src: str) -> str:
    """Copie ușoară a clipului original (latura mică 1080, 30 fps, H.264), făcută o singură dată.
    Clipurile de pe telefon (4K, HEVC, 60 fps) deschise de mai multe ori odată umpleau memoria serverului."""
    import hashlib
    from ..config import MEDIA
    if not os.path.exists(src):
        return src
    d = MEDIA / ".proxy"
    d.mkdir(parents=True, exist_ok=True)
    st = os.stat(src)
    dst = d / (hashlib.sha1(f"{src}{st.st_size}{st.st_mtime}".encode()).hexdigest()[:16] + ".mp4")
    if dst.exists() and dst.stat().st_size > 0:
        return str(dst)
    try:
        info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height,codec_name,r_frame_rate", "-of", "csv=p=0", src],
                              capture_output=True, text=True, timeout=60).stdout.strip().split(",")
        w, h, codec = int(info[1]), int(info[2]), info[0]
        num, den = (info[3].split("/") + ["1"])[:2]
        fps = float(num) / float(den or 1)
        if codec == "h264" and min(w, h) <= 1080 and fps <= 31:
            return src           # e deja ușor
    except Exception:
        pass
    tmpd = str(dst) + ".part.mp4"
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-vf",
                        "scale='if(lt(iw,ih),min(1080,iw),-2)':'if(lt(iw,ih),-2,min(1080,ih))',fps=30,format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-g", "30",
                        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", tmpd], capture_output=True, text=True)
    if r.returncode == 0:
        os.replace(tmpd, dst)
        return str(dst)
    if os.path.exists(tmpd):
        os.remove(tmpd)
    return src


def _render(edit: Edit, out: str, preset: str, tmp: str) -> dict:
    from dataclasses import replace as _rp
    edit.parts = [_image_clip(p, tmp, k) if p.is_image else _rp(p, src=proxy(p.src)) for k, p in enumerate(edit.parts)]
    parts = edit.parts
    tl, total = timeline(parts)
    inputs, chains = [], []
    nin = [0]

    def add(*args):
        inputs.extend(args)
        nin[0] += 1
        return nin[0] - 1
    seek = []
    for p in parts:   # căutare rapidă: decodăm doar bucata necesară, nu tot clipul de la început
        so = 0.0 if p.is_image else max(0.0, p.start - 1.0)
        seek.append(so)
        add("-ss", f"{so:.3f}", "-i", p.src) if so else add("-i", p.src)
    for i, p in enumerate(parts):
        L = p.length
        if p.is_image:
            n = int(L * FPS) + 1
            z = "min(zoom+0.0011,1.2)" if p.kenburns == "in" else "if(eq(on,0),1.2,max(zoom-0.0011,1.0))"
            chains.append(
                f"[{i}:v]scale={int(W * 1.25)}:{int(H * 1.25)}:force_original_aspect_ratio=increase,"
                f"crop={int(W * 1.25)}:{int(H * 1.25)},zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={n}:s={W}x{H}:fps={FPS},setpts=N/{FPS}/TB,tpad=stop_mode=clone:stop_duration=1.5,trim=duration={L:.3f},"
                f"setpts=PTS-STARTPTS,fps={FPS},setsar=1,format=yuv420p,settb=AVTB[v{i}]")
            chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{L:.3f}[a{i}]")
        else:
            sp = f",setpts=PTS/{p.speed}" if p.speed != 1.0 else ""
            fz = f",tpad=stop_mode=clone:stop_duration={p.freeze:.2f}" if p.freeze else ""
            so = seek[i]
            head = f"[{i}:v]trim=start={p.start - so:.3f}:end={p.end - so:.3f},setpts=PTS-STARTPTS{sp},fps={FPS}"
            # siguranță: fiecare bucată are exact lungimea calculată (altfel tranzițiile taie clipul)
            tail = f"{fz},tpad=stop_mode=clone:stop_duration=1.5,trim=duration={L:.3f},setpts=PTS-STARTPTS,fps={FPS},setsar=1,format=yuv420p,settb=AVTB[v{i}]"
            if p.frame == "larg":   # tot cadrul, cu fundal estompat
                chains.append(f"{head},split[lb{i}][lf{i}]")
                chains.append(f"[lb{i}]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},"
                              f"boxblur=10:2,scale={W}:{H},eq=brightness=-0.08[lbb{i}]")
                chains.append(f"[lf{i}]scale={W}:{H}:force_original_aspect_ratio=decrease[lff{i}]")
                chains.append(f"[lbb{i}][lff{i}]overlay=(W-w)/2:(H-h)/2{tail}")
            elif p.frame == "split":  # ecran împărțit: sus bucata, jos momentul-cheie din același clip (prim-plan)
                chains.append(f"{head},scale={W}:{H // 2}:force_original_aspect_ratio=increase,crop={W}:{H // 2}[st{i}]")
                j = add("-ss", f"{so:.3f}", "-i", p.src)
                chains.append(f"[{j}:v]trim=start={p.start - so:.3f}:end={p.end - so:.3f},setpts=PTS-STARTPTS{sp},fps={FPS},"
                              f"scale={int(W * 1.5)}:{int(H * 0.75)}:force_original_aspect_ratio=increase,"
                              f"crop={W}:{H // 2}:x='(iw-ow)/2':y='(ih-oh)*0.3'[sb{i}]")
                chains.append(f"[st{i}][sb{i}]vstack,drawbox=x=0:y={H // 2 - 4}:w={W}:h=8:color=black@0.9:t=fill{tail}")
            else:
                chains.append(f"{head},{_frame_chain(p, L)}{tail}")
            if _has_audio(p.src) and not p.mute and p.speed_audio:
                at = ""
                if p.speed != 1.0:
                    at = f",atempo={max(0.5, p.speed)},volume=0.55"
                chains.append(f"[{i}:a]atrim=start={p.start - so:.3f}:end={p.end - so:.3f},asetpts=PTS-STARTPTS{at},"
                              f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{L:.3f}[a{i}]")
            else:
                chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{L:.3f}[a{i}]")
    # ---- tranziții (video: xfade, sunet: acrossfade) ----
    v, a = "[v0]", "[a0]"
    whoosh_at = []
    acc_len = parts[0].length
    cyc = 0
    for i in range(1, len(parts)):
        p = parts[i]
        td = _td(p)
        if p.trans == "cut":
            tr = "fade"
        elif p.trans == "auto":
            tr = TRANS_CYCLE[cyc % len(TRANS_CYCLE)]
            cyc += 1
        else:
            tr = p.trans
        off = acc_len - td
        chains.append(f"{v}[v{i}]xfade=transition={tr}:duration={td}:offset={off:.3f}[x{i}]")
        chains.append(f"{a}[a{i}]acrossfade=d={td}[y{i}]")
        if p.trans != "cut" and edit.whoosh:
            whoosh_at.append(max(0.0, off - 0.15))
        v, a = f"[x{i}]", f"[y{i}]"
        acc_len = off + p.length
    total = acc_len
    # ---- culori, texte, bară de progres ----
    ass = os.path.join(tmp, "text.ass")
    _ass(edit, tl, total, ass)
    grade = (LOOKS.get(edit.look, LOOKS["auto"]) + ",") if edit.grade else ""
    if edit.letterbox:
        grade += f"drawbox=x=0:y=0:w={W}:h=210:color=black:t=fill,drawbox=x=0:y={H - 210}:w={W}:h=210:color=black:t=fill,"
    chains.append(f"{v}{grade}subtitles='{_fp(ass)}':fontsdir='{_fp(os.path.dirname(FONT_BOLD))}'[tv]")
    chains.append(f"color=c={_hex(edit.accent)}:s={W}x12:r={FPS}[bar]")
    chains.append(f"[tv][bar]overlay=x='-w+W*t/{total:.3f}':y=H-12:shortest=1[vout]")
    # ---- sunet: original + whoosh pe tranziții + muzică ----
    mix = [a]
    events = [(t, "whoosh") for t in whoosh_at] + list(edit.sfx)
    if edit.text_sfx:   # sunet scurt când apare textul (hook-ul și textele de pe bucăți)
        if edit.hook:
            events.append((0.05, "swish"))
        for (a0, b0), p in zip(tl, parts):
            if p.text:
                events.append((a0 + 0.12, "swish"))
    for kind in ("whoosh", "boing", "impact", "riser", "swish"):
        ts = [t for t, k in events if k == kind]
        if not ts:
            continue
        si = add("-i", _sfx(tmp, kind))
        chains.append(f"[{si}:a]asplit={len(ts)}" + "".join(f"[{kind}{j}]" for j in range(len(ts))))
        for j, t in enumerate(ts):
            ms = int(t * 1000)
            chains.append(f"[{kind}{j}]adelay={ms}|{ms}[{kind}d{j}]")
            mix.append(f"[{kind}d{j}]")
    if not (edit.music and os.path.exists(edit.music)) and edit.mood in MOODS:
        edit.music = _mood_bed(tmp, edit.mood, total)   # doar muzica ta, pe categoria potrivită
    if edit.music and os.path.exists(edit.music):
        mi = add("-stream_loop", "-1", "-i", edit.music)
        mv = 0.16 if not edit.mood else 0.26
        chains.append(f"[{mi}:a]volume={mv},atrim=0:{total:.3f},aresample=48000,aformat=channel_layouts=stereo[mus]")
        mix.append("[mus]")
    chains.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0,"
                  f"loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st={total - 0.6:.2f}:d=0.6[aout]")
    cmd = ["ffmpeg", "-v", "error", "-y", "-filter_threads", "1", *inputs, "-filter_complex", ";".join(chains),
           "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", preset, "-crf", "20",
           "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
           "-t", f"{total:.3f}", out]
    if os.environ.get("RENDER_DEBUG"):
        open(os.environ["RENDER_DEBUG"], "w").write("\n".join(map(str, cmd)))
    r = _run_progress(cmd, total, tmp)
    if r.returncode != 0:
        lines = [l for l in r.stderr.strip().splitlines() if l.strip()]
        import logging
        logging.getLogger("render").error("ffmpeg stderr:\n%s", "\n".join(lines[:40]))
        key = [l for l in lines if any(k in l for k in ("Error", "Invalid", "No such", "not found", "Unable", "failed", "Cannot"))]
        raise RuntimeError("Montajul a eșuat (ffmpeg): " + " | ".join((key or lines)[:4])[:700])
    thumb = out.rsplit(".", 1)[0] + ".jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.9", "-i", out, "-frames:v", "1", "-q:v", "3", thumb], check=True)
    return {"path": out, "thumb": thumb, "duration": round(total, 2), "timeline": tl}


def edit_from_dict(d: dict) -> Edit:
    d = dict(d)
    parts = [Part(**p) for p in d.pop("parts", [])]
    d["sfx"] = [tuple(x) for x in d.get("sfx", [])]
    d["subtitles"] = [tuple(x) for x in d.get("subtitles", [])]
    return Edit(parts=parts, **{k: v for k, v in d.items() if k in Edit.__dataclass_fields__})
