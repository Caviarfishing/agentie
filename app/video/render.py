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

    @property
    def is_image(self) -> bool:
        return self.src.lower().endswith(IMG_EXT)

    @property
    def length(self) -> float:
        return self.dur if self.is_image else (self.end - self.start) / self.speed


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
    grade: bool = True


def _td(p: Part) -> float:
    return 0.04 if p.trans == "cut" else 0.3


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
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    pop = r"{\fscx70\fscy70\t(0,160,\fscx108\fscy108)\t(160,260,\fscx100\fscy100)}"
    cta_len = 1.6 if total < 12 else 2.4
    hook_end = min(edit.hook_secs, total - cta_len - 0.1)
    if edit.brand_tag:
        lines.append(f"Dialogue: 0,{_ts(0)},{_ts(total - cta_len)},Tag,,0,0,0,,{_esc(edit.brand_tag)}")
    lines.append(f"Dialogue: 2,{_ts(0.05)},{_ts(hook_end)},Hook,,0,0,0,,{{\\fad(0,180)}}{pop}{_wrap(_esc(edit.hook), 18)}")
    for (a, b), p in zip(tl, edit.parts):
        if p.text:
            lines.append(f"Dialogue: 1,{_ts(a + 0.15)},{_ts(b - 0.1)},Big,,0,0,0,,{{\\fad(0,150)}}{pop}{_wrap(_esc(p.text), 18)}")
    for t0, t1, txt in edit.subtitles:
        if t0 < hook_end - 0.1 or t1 > total - cta_len:
            continue
        if isinstance(txt, list):  # karaoke: cuvântul spus se colorează în auriu
            body = "".join(f"{{\\kf{max(1, int((w1 - w0) * 100))}}}{_esc(w).upper()} " for w0, w1, w in txt)
        else:
            body = _esc(txt).upper()
        lines.append(f"Dialogue: 0,{_ts(t0)},{_ts(t1)},Sub,,0,0,0,,{{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}}{body}")
    title, _, link = edit.cta.partition(":")
    cs = total - cta_len
    cta = _wrap(_esc(title.strip()), 20)
    if link.strip():
        cta += r"\N{\fs46\c" + acc + "}" + _esc(link.strip())
    lines.append(f"Dialogue: 3,{_ts(cs + 0.1)},{_ts(total)},Cta,,0,0,0,,{{\\fad(250,0)}}{pop}{cta}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return hook_end, cs


def _whoosh(tmp: str) -> str:
    p = os.path.join(tmp, "whoosh.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.5:c=pink:a=0.5",
                    "-af", "highpass=f=400,lowpass=f=7000,afade=t=in:d=0.28:curve=exp,afade=t=out:st=0.28:d=0.22,volume=0.55,"
                           "aresample=48000,aformat=channel_layouts=stereo", p], check=True)
    return p


def render(edit: Edit, out: str, preset: str = "veryfast") -> dict:
    tmp = tempfile.mkdtemp(prefix="render_", dir=str(TMP))
    try:
        return _render(edit, out, preset, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _render(edit: Edit, out: str, preset: str, tmp: str) -> dict:
    parts = edit.parts
    tl, total = timeline(parts)
    inputs, chains = [], []
    for i, p in enumerate(parts):
        inputs += ["-i", p.src]
        L = p.length
        if p.is_image:
            n = int(L * FPS) + 1
            z = "min(zoom+0.0011,1.2)" if p.kenburns == "in" else "if(eq(on,0),1.2,max(zoom-0.0011,1.0))"
            chains.append(
                f"[{i}:v]scale={int(W * 1.25)}:{int(H * 1.25)}:force_original_aspect_ratio=increase,"
                f"crop={int(W * 1.25)}:{int(H * 1.25)},zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={n}:s={W}x{H}:fps={FPS},trim=duration={L:.3f},setsar=1,format=yuv420p,settb=AVTB[v{i}]")
            chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{L:.3f}[a{i}]")
        else:
            sp = f",setpts=PTS/{p.speed}" if p.speed != 1.0 else ""
            z0 = p.zoom
            mv = (f",scale=w='trunc({W}*{z0}*(1+{p.push}*t/{L:.3f})/2)*2':h='trunc({H}*{z0}*(1+{p.push}*t/{L:.3f})/2)*2'"
                  f":eval=frame,crop={W}:{H}") if (p.push or z0 != 1.0) else ""
            chains.append(
                f"[{i}:v]trim=start={p.start:.3f}:end={p.end:.3f},setpts=PTS-STARTPTS{sp},fps={FPS},"
                f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}{mv},setsar=1,format=yuv420p,settb=AVTB[v{i}]")
            if _has_audio(p.src) and not p.mute:
                at = ""
                if p.speed != 1.0:
                    at = f",atempo={max(0.5, p.speed)},volume=0.55"
                chains.append(f"[{i}:a]atrim=start={p.start:.3f}:end={p.end:.3f},asetpts=PTS-STARTPTS{at},"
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
        if p.trans != "cut":
            whoosh_at.append(max(0.0, off - 0.15))
        v, a = f"[x{i}]", f"[y{i}]"
        acc_len = off + p.length
    total = acc_len
    # ---- culori, texte, bară de progres ----
    ass = os.path.join(tmp, "text.ass")
    _ass(edit, tl, total, ass)
    grade = "eq=contrast=1.08:saturation=1.25:gamma=0.97,unsharp=5:5:0.55,vignette=angle=PI/5," if edit.grade else ""
    chains.append(f"{v}{grade}subtitles='{_fp(ass)}':fontsdir='{_fp(os.path.dirname(FONT_BOLD))}'[tv]")
    chains.append(f"color=c={_hex(edit.accent)}:s={W}x12:r={FPS}[bar]")
    chains.append(f"[tv][bar]overlay=x='-w+W*t/{total:.3f}':y=H-12:shortest=1[vout]")
    # ---- sunet: original + whoosh pe tranziții + muzică ----
    mix = [a]
    idx = len(parts)
    if whoosh_at:
        inputs += ["-i", _whoosh(tmp)]
        wi = idx
        idx += 1
        n = len(whoosh_at)
        chains.append(f"[{wi}:a]asplit={n}" + "".join(f"[w{j}]" for j in range(n)))
        for j, t in enumerate(whoosh_at):
            ms = int(t * 1000)
            chains.append(f"[w{j}]adelay={ms}|{ms}[wd{j}]")
            mix.append(f"[wd{j}]")
    if edit.music and os.path.exists(edit.music):
        inputs += ["-stream_loop", "-1", "-i", edit.music]
        chains.append(f"[{idx}:a]volume=0.16,atrim=0:{total:.3f},aresample=48000,aformat=channel_layouts=stereo[mus]")
        mix.append("[mus]")
        idx += 1
    chains.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0,"
                  f"loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st={total - 0.6:.2f}:d=0.6[aout]")
    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chains),
           "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", preset, "-crf", "20",
           "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
           "-t", f"{total:.3f}", out]
    subprocess.run(cmd, check=True)
    thumb = out.rsplit(".", 1)[0] + ".jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.9", "-i", out, "-frames:v", "1", "-q:v", "3", thumb], check=True)
    return {"path": out, "thumb": thumb, "duration": round(total, 2), "timeline": tl}
