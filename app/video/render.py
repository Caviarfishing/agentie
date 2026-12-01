"""Montajul: din bucăți de video și poze face un clip vertical 1080×1920 cu hook, text, subtitrări, bară de progres și final cu îndemn."""
import os
import subprocess
import tempfile
import textwrap
from dataclasses import dataclass, field

from ..config import FONT_BOLD, FONT_SEMI, TMP

W, H, FPS = 1080, 1920, 30


@dataclass
class Part:
    src: str                 # cale video sau imagine
    start: float = 0.0       # pentru video
    end: float = 0.0         # pentru video
    dur: float = 3.0         # pentru imagine
    zoom: float = 1.0        # „punch-in” pe video (1.0 = fără)
    kenburns: str = "in"     # pentru imagine: in | out
    text: str = ""           # text mare afișat pe toată durata bucății (fraze, date)
    speed: float = 1.0       # 1.0 normal; 0.5 = slow-motion pe momentul-cheie

    @property
    def is_image(self) -> bool:
        return self.src.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))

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
    subtitles: list[tuple[float, float, str]] = field(default_factory=list)  # în timpul clipului final
    music: str = ""


def _has_audio(path: str) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", path], capture_output=True, text=True)
    return bool(r.stdout.strip())


def _wrap(text: str, width: int) -> str:
    return "\n".join(textwrap.wrap(text, width=width, break_long_words=False)) or " "


def _txt(tmp: str, name: str, content: str) -> str:
    p = os.path.join(tmp, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return _fp(p)


def _fp(p: str) -> str:
    """Cale sigură în filtrele ffmpeg, și pe Windows (I:\\... → I\\:/...)."""
    return str(p).replace("\\", "/").replace(":", r"\:")


def _hex(c: str) -> str:
    return "0x" + c.lstrip("#")


def _ass(subs, path, accent):
    def ts(t):
        h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
        return f"{h}:{m:02d}:{s:05.2f}"
    a = accent.lstrip("#")
    ass_accent = f"&H00{a[4:6]}{a[2:4]}{a[0:2]}"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,Inter Black,78,&H00FFFFFF,{ass_accent},&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,70,70,560,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for t0, t1, txt in subs:
        lines.append(f"Dialogue: 0,{ts(t0)},{ts(t1)},Sub,,0,0,0,,{txt.upper()}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def render(edit: Edit, out: str, preset: str = "veryfast") -> dict:
    tmp = tempfile.mkdtemp(prefix="render_", dir=str(TMP))
    inputs, chains, vlabels, alabels = [], [], [], []
    t_cursor, timeline = 0.0, []
    for i, p in enumerate(edit.parts):
        if p.is_image:
            inputs += ["-i", p.src]
            n = int(p.dur * FPS)
            z = "min(zoom+0.0010,1.18)" if p.kenburns == "in" else "if(eq(on,0),1.18,max(zoom-0.0010,1.0))"
            chains.append(
                f"[{i}:v]scale={int(W * 1.25)}:{int(H * 1.25)}:force_original_aspect_ratio=increase,"
                f"crop={int(W * 1.25)}:{int(H * 1.25)},zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={n}:s={W}x{H}:fps={FPS},setsar=1,format=yuv420p[v{i}]")
            chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{p.dur:.3f}[a{i}]")
        else:
            inputs += ["-i", p.src]
            zw, zh = int(W * p.zoom / 2) * 2, int(H * p.zoom / 2) * 2
            sp = f",setpts=PTS/{p.speed}" if p.speed != 1.0 else ""
            chains.append(
                f"[{i}:v]trim=start={p.start:.3f}:end={p.end:.3f},setpts=PTS-STARTPTS{sp},fps={FPS},"
                f"scale={zw}:{zh}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuv420p[v{i}]")
            if _has_audio(p.src):
                at = f",atempo={p.speed}" if p.speed != 1.0 else ""
                chains.append(f"[{i}:a]atrim=start={p.start:.3f}:end={p.end:.3f},asetpts=PTS-STARTPTS{at},"
                              f"aresample=48000,aformat=channel_layouts=stereo[a{i}]")
            else:
                chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{p.length:.3f}[a{i}]")
        vlabels.append(f"[v{i}]")
        alabels.append(f"[a{i}]")
        timeline.append((t_cursor, t_cursor + p.length, p))
        t_cursor += p.length
    total = t_cursor
    n = len(edit.parts)
    chains.append("".join(f"{v}{a}" for v, a in zip(vlabels, alabels)) + f"concat=n={n}:v=1:a=1[cv][ca]")

    # ---- straturi de text ----
    acc = _hex(edit.accent)
    v = "[cv]"
    steps = []
    if edit.brand_tag:
        f_tag = _txt(tmp, "tag.txt", edit.brand_tag)
        steps.append(f"drawtext=fontfile='{_fp(FONT_SEMI)}':textfile='{f_tag}':fontsize=38:fontcolor=white@0.9:"
                     f"x=48:y=86:shadowcolor=black@0.6:shadowx=2:shadowy=2")
    for k, (a, b, p) in enumerate(timeline):
        if p.text:
            f_p = _txt(tmp, f"part{k}.txt", _wrap(p.text, 18))
            steps.append(f"drawtext=fontfile='{_fp(FONT_BOLD)}':textfile='{f_p}':fontsize=82:fontcolor=white:line_spacing=14:"
                         f"borderw=6:bordercolor=black@0.85:x=(w-text_w)/2:y=(h-text_h)/2-120:"
                         f"enable='between(t,{a + 0.05:.2f},{b - 0.05:.2f})':alpha='min(1,(t-{a:.2f})/0.25)'")
    cta_len = 1.6 if total < 12 else 2.4
    hook_end = min(edit.hook_secs, total - cta_len - 0.1)
    f_hook = _txt(tmp, "hook.txt", _wrap(edit.hook, 16))
    steps.append(f"drawtext=fontfile='{_fp(FONT_BOLD)}':textfile='{f_hook}':fontsize=88:fontcolor=black:line_spacing=12:"
                 f"box=1:boxcolor={acc}:boxborderw=26:x=(w-text_w)/2:y=h*0.17:"
                 f"enable='between(t,0,{hook_end:.2f})':alpha='min(1,t/0.12)'")
    cta_start = total - cta_len
    title, _, link = edit.cta.partition(":")
    f_cta = _txt(tmp, "cta.txt", _wrap(title.strip(), 20))
    on = f"enable='gte(t,{cta_start:.2f})':alpha='min(1,(t-{cta_start:.2f})/0.3)'"
    steps.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.5:t=fill:enable='gte(t,{cta_start:.2f})'")
    steps.append(f"drawtext=fontfile='{_fp(FONT_BOLD)}':textfile='{f_cta}':fontsize=72:fontcolor=white:line_spacing=14:"
                 f"x=(w-text_w)/2:y=h/2-text_h-20:{on}")
    if link.strip():
        f_link = _txt(tmp, "link.txt", link.strip())
        steps.append(f"drawtext=fontfile='{_fp(FONT_SEMI)}':textfile='{f_link}':fontsize=48:fontcolor={acc}:"
                     f"x=(w-text_w)/2:y=h/2+30:{on}")
    if edit.subtitles:
        ass = os.path.join(tmp, "subs.ass")
        _ass(edit.subtitles, ass, edit.accent)
        steps.append(f"subtitles='{_fp(ass)}':fontsdir='{_fp(os.path.dirname(FONT_BOLD))}'")
    chains.append(f"{v}{','.join(steps)}[tv]")
    chains.append(f"color=c={acc}:s={W}x12:r={FPS}[bar]")
    chains.append(f"[tv][bar]overlay=x='-w+W*t/{total:.3f}':y=H-12:shortest=1[vout]")

    # ---- sunet ----
    if edit.music and os.path.exists(edit.music):
        inputs += ["-stream_loop", "-1", "-i", edit.music]
        mi = n
        chains.append(f"[{mi}:a]volume=0.16,atrim=0:{total:.3f},aresample=48000[mus]")
        chains.append("[ca][mus]amix=inputs=2:duration=first:normalize=0[mix]")
        chains.append("[mix]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st=%.2f:d=0.6[aout]" % (total - 0.6))
    else:
        chains.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st=%.2f:d=0.6[aout]" % (total - 0.6))

    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chains),
           "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", preset, "-crf", "21",
           "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
           "-t", f"{total:.3f}", out]
    try:
        subprocess.run(cmd, check=True)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    thumb = out.rsplit(".", 1)[0] + ".jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.9", "-i", out, "-frames:v", "1", "-q:v", "3", thumb], check=True)
    return {"path": out, "thumb": thumb, "duration": round(total, 2), "timeline": [(a, b) for a, b, _ in timeline]}
