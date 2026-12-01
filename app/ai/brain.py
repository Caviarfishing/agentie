"""Creierul agenției: înțelege ce e în clip, scrie hook-uri, texte, hashtaguri, scripturi și analizează ce a mers.

Folosește Claude prin API (cheia în .env: ANTHROPIC_API_KEY). Fără cheie, merge pe șabloane simple ca să nu se oprească nimic."""
import base64
import json
import logging
import random
import re
import subprocess

from ..config import ANTHROPIC_API_KEY, ANTHROPIC_MODEL

log = logging.getLogger(__name__)

HOOK_STYLES = ["intrebare", "curiozitate", "afirmatie", "numar", "provocare"]

RULES = """Reguli pentru hook (primele 2-3 secunde, text pe ecran):
- maxim 8 cuvinte, în română cu diacritice, vorbit, ca un om nu ca o reclamă;
- trebuie să oprească scroll-ul: tensiune, curiozitate, o întrebare, un număr, o provocare;
- fără minciuni sau promisiuni false, fără clickbait care nu e în clip; nu inventa greutăți sau cifre;
- fără emoji în hook;
- nu pomeni aplicații, site-uri sau linkuri: totul e pentru contul de TikTok.
Descrierea: 1-3 propoziții scurte, plus o întrebare care provoacă comentarii.
"""


def api_key() -> str:
    if ANTHROPIC_API_KEY:
        return ANTHROPIC_API_KEY
    try:
        from ..db import get_setting
        return get_setting("anthropic_key").strip()
    except Exception:
        return ""


def _client():
    key = api_key()
    if not key:
        return None
    import anthropic
    return anthropic.Anthropic(api_key=key)


def _ask(system: str, content, max_tokens=1500) -> dict | None:
    c = _client()
    if not c:
        return None
    try:
        msg = c.messages.create(model=ANTHROPIC_MODEL, max_tokens=max_tokens, system=system,
                                messages=[{"role": "user", "content": content}])
        txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        m = re.search(r"\{.*\}", txt, re.S)
        return json.loads(m.group(0)) if m else None
    except Exception as e:
        log.warning("AI indisponibil: %s", e)
        return None


def _frames(path: str, times: list[float]) -> list[dict]:
    out = []
    for t in times:
        jpg = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                              "-vf", "scale=480:-2", "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True).stdout
        if jpg:
            out.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(jpg).decode()}})
    return out


def _system(brand: dict) -> str:
    return (f"Ești echipa de social media a brandului „{brand['name']}”. Nișa: {brand['niche']}. "
            f"Publicul: {brand['audience']}. Valori: {brand['values']}. Scrii doar în română. "
            "Răspunzi DOAR cu JSON valid.")


HOOK_POOL = {
    "intrebare": ["Tu ai fi scos peștele ăsta?", "Ghicește cât trage", "Ce ai fi făcut în locul meu?", "Cât crezi că are?",
                  "Ai rezista la o asemenea trasă?", "Tu pe ce momeală ai fi mers?", "Ai mai văzut așa ceva în Deltă?",
                  "Mai ții minte prima ta captură mare?", "Cine câștigă: eu sau crapul?", "Ce oră crezi că era?"],
    "curiozitate": ["Nu credeam că o să-l scot…", "Uită-te până la final", "Asta n-am mai văzut", "Stai să vezi ce iese din apă",
                    "Nimeni nu se aștepta la asta", "Linia a plecat la 4 dimineața…", "N-am filmat niciodată așa ceva",
                    "Ce s-a întâmplat după a fost incredibil", "Totul s-a schimbat în ultima secundă"],
    "afirmatie": ["Așa arată o zi bună în Deltă", "Momentul pentru care pescuim", "Liniștea dinaintea trasei",
                  "Delta nu iartă greșelile", "Pentru asta mă trezesc la 3 dimineața", "Răbdarea plătește mereu",
                  "Aici se pescuiește altfel"],
    "numar": ["3 secunde care contează", "1 greșeală și l-ai pierdut", "20 de minute de luptă", "2 nopți pentru o trasă",
              "5 ore de așteptare, 10 secunde de adrenalină"],
    "provocare": ["Spune-mi că nu-ți tremură mâinile", "Doar pescarii adevărați înțeleg", "Arată-i asta prietenului tău de pescuit",
                  "Încearcă să nu zâmbești", "Dacă ai răbdare, uită-te până la capăt"],
}
ANGLES = ["suspans: nu dezvălui rezultatul", "umor ușor, autoironie de pescar", "poveste personală la persoana I",
          "fapt surprinzător despre crapi sau Deltă", "provocare directă pentru privitor", "emoție: liniștea și natura Deltei",
          "tensiune: lupta și riscul de a pierde peștele", "nostalgie: momentele sezonului", "mister: ce e pe fir?",
          "mândrie: captura vieții"]


def _angle() -> str:
    """Unghi creativ ales la întâmplare: promptul și textul diferă la fiecare video."""
    return f"\nUnghiul creativ de data asta: {random.choice(ANGLES)}. Formulări noi, nu clișee.\n"


def _fallback_hooks(brand, avoid=None) -> list[dict]:
    used = {h.lower() for h in (avoid or [])}
    styles = random.sample(HOOK_STYLES, 3)
    out = []
    for st in styles:
        fresh = [h for h in HOOK_POOL[st] if h.lower() not in used] or HOOK_POOL[st]
        out.append({"text": random.choice(fresh), "style": st})
    return out


def recap_hook(brand: dict, title: str, avoid: list[str] | None = None) -> dict:
    prompt = (f"Facem un colaj rapid, tip trailer de film, cu cele mai tari momente. Titlul de final: „{title}”.\n"
              f"{RULES}{_avoid(avoid)}{_angle()}Scrie hook-ul de început (maxim 7 cuvinte) care te face să stai până la final.\n"
              "JSON: {\"text\": \"...\", \"style\": \"curiozitate|intrebare|afirmatie|numar|provocare\"}")
    r = _ask(_system(brand), prompt, max_tokens=200)
    if r and r.get("text"):
        return r
    used = {h.lower() for h in (avoid or [])}
    pool = [h for h in ["Ce s-a întâmplat sezonul ăsta 👇", "Tot sezonul în 20 de secunde", "Cele mai tari momente",
                        "Așa a fost vara în Deltă", "N-o să uit sezonul ăsta"] if h.lower() not in used] or ["Cele mai tari momente"]
    return {"text": random.choice(pool), "style": "curiozitate"}


def _avoid(avoid) -> str:
    return ("\nNu repeta și nu reformula aceste hook-uri folosite deja: " + "; ".join(avoid) + "\n") if avoid else ""


DIRECTOR = """Ești regizorul de montaj al contului. Primești cadre din clipul brut, fiecare cu secunda lui (t=...),
plus scorul de acțiune pe secunde și ce se aude. Uită-te atent la ce se întâmplă în fiecare cadru.
1. Împarte clipul pe scene (început, sfârșit, ce se vede: pregătire, lansare, așteptare, trasă, luptă, mulinetă,
   peștele la suprafață, mincior, captura ținută în mâini, cântar, eliberare, peisaj, reacție etc.).
2. Alege momentele-cheie (secunda exactă) și cât de importante sunt (1-10). Momentele moarte (nimic nu se întâmplă,
   imagine tremurată fără subiect, camera spre pământ) NU intră în montaj.
3. Gândește montajul ca o poveste scurtă pentru TikTok (12-35 secunde): primele 2 secunde trebuie să oprească scroll-ul
   (poți începe cu un flash din momentul cel mai tare, apoi povestea), tensiune la mijloc, răsplata (peștele) spre final.
   Pentru fiecare bucată: start, end (secunde din clipul original), speed (1 normal, 0.5 slow-motion doar pe momente
   spectaculoase și scurte), frame (normal | macro = detaliu strâns | reactie = prim-plan pe om | larg = tot cadrul),
   text scurt pe ecran (max 6 cuvinte, opțional, doar unde ajută povestea).
   Bucăți între 0.8 și 6 secunde. Nu repeta aceeași secundă de două ori, în afară de flash-ul de la început.
4. Alege stilul de montaj potrivit: cinematic | comedy | actiune | documentar | emotional | viral.
5. Alege atmosfera sonoră (music): linistit (peisaj, apus, așteptare) | suspans (trasă, luptă) | epic (captura, final
   puternic) | vesel (amuzant) | fara (când sunetul original e important, ex. vorbit)."""


def _frames_at(path: str, times: list[float]) -> list[dict]:
    out = []
    for t in times:
        img = _frames(path, [t])
        if img:
            out += [{"type": "text", "text": f"t={t:.1f}s"}] + img
    return out


def direct(brand: dict, path: str, an: dict, transcript: str = "", avoid: list[str] | None = None) -> dict | None:
    """Regizorul AI: vede clipul, îl împarte pe scene, alege momentele-cheie și planul de montaj."""
    if not _client():
        return None
    d = an["duration"]
    n = int(min(28, max(10, d / 1.5)))
    times = sorted({round(d * (i + 0.5) / n, 1) for i in range(n)} | {round(an["best_t"], 1)})
    step = an["step"]
    sc = an["score"]
    per_sec = [round(max(sc[int(t / step):int((t + 1) / step)] or [0]), 2) for t in range(int(d))]
    content = _frames_at(path, times) + [{"type": "text", "text": (
        f"{_prefs()}Durata clipului: {d:.1f} s. Acțiune pe secunde (0-1): {per_sec}\n"
        f"Ce se aude: {transcript[:1500] or '(fără vorbire)'}\n\n{DIRECTOR}\n\n{RULES}{_avoid(avoid)}{_angle()}\n"
        "Răspunde DOAR cu JSON: {\"scenes\": [{\"start\": 0, \"end\": 0, \"what\": \"...\"}], "
        "\"key_moments\": [{\"t\": 0, \"what\": \"...\", \"importance\": 1}], "
        "\"plan\": {\"style\": \"...\", \"music\": \"linistit|suspans|epic|vesel|fara\", \"segments\": [{\"start\": 0, \"end\": 0, \"speed\": 1, \"frame\": \"normal\", \"text\": \"\"}], "
        "\"why\": \"de ce ai gândit montajul așa, o propoziție\"}, "
        "\"description\": \"ce se vede, pe scurt\", "
        "\"hooks\": [{\"text\": \"...\", \"style\": \"intrebare|curiozitate|afirmatie|numar|provocare\"} x5], "
        "\"caption\": \"...\", \"hashtags\": [\"#...\"]}")}]
    r = _ask(_system(brand), content, max_tokens=3000)
    if r and r.get("plan", {}).get("segments") and r.get("hooks"):
        return r
    return None


def _prefs() -> str:
    """Stilul tău, scris o dată în Setări: regizorul ține cont de el la fiecare montaj."""
    try:
        from ..db import get_setting
        p = get_setting("stilul_meu").strip()
        L = get_setting("durata").strip()
    except Exception:
        return ""
    out = ""
    if p:
        out += f"PREFERINȚELE PROPRIETARULUI CONTULUI (respectă-le): {p}\n"
    if L:
        out += f"Durata dorită a clipurilor: {L} secunde.\n"
    return out


MULTI = """Ești regizorul contului. Ai mai jos clipurile din galerie, fiecare cu id, durată, descriere, scene și
momente-cheie (secundele sunt din clipul acela). Fă UN singur film TikTok din ele, ca un regizor de film scurt:
alege cele mai bune momente din mai multe clipuri, așază-le ca poveste (început care oprește scroll-ul, tensiune,
răsplată la final), pune în lumină ce contează (peștele, lupta, reacția, natura), cu ritm și variație.
Pentru fiecare bucată: asset (id-ul clipului), start, end (secunde din clipul acela), speed (1 sau 0.5 doar pe momente
spectaculoase scurte), frame (normal | macro | reactie | larg), text scurt opțional (max 6 cuvinte), transition
(cut | fade | fadewhite | zoomin | smoothleft | dissolve). Bucăți de 0.6-5 secunde. Ultima bucată poate fi
„freeze” (imagine înghețată pe captură) dacă ajută finalul."""


def direct_multi(brand: dict, library: list[dict], request: str = "", avoid: list[str] | None = None) -> dict | None:
    """Regizor pe mai multe clipuri: din galerie (sau ce ceri tu) face un singur film."""
    if not _client() or not library:
        return None
    lib = json.dumps(library, ensure_ascii=False)[:60000]
    prompt = (f"{_prefs()}" + (f"CEREREA PROPRIETARULUI: „{request}”. Alege DOAR clipurile care se potrivesc cererii.\n" if request else "")
              + f"GALERIA: {lib}\n\n{MULTI}\n\n{RULES}{_avoid(avoid)}{_angle()}\n"
              "Dacă nimic din galerie nu se potrivește cererii, întoarce segments gol și explică în why.\n"
              "JSON: {\"title\": \"titlu scurt pentru final, opțional\", \"style\": \"cinematic|comedy|actiune|documentar|emotional|viral\", "
              "\"music\": \"linistit|suspans|epic|vesel|fara (atmosfera sonoră potrivită)\", "
              "\"segments\": [{\"asset\": 0, \"start\": 0, \"end\": 0, \"speed\": 1, \"frame\": \"normal\", \"text\": \"\", "
              "\"transition\": \"cut\", \"freeze\": false}], \"hook\": {\"text\": \"...\", \"style\": \"...\"}, "
              "\"caption\": \"...\", \"hashtags\": [\"#...\"], \"why\": \"o propoziție\"}")
    r = _ask(_system(brand), prompt, max_tokens=3000)
    return r if r and r.get("hook") else None


def video_ideas(brand: dict, path: str, an: dict, transcript: str = "", avoid: list[str] | None = None) -> dict:
    r = direct(brand, path, an, transcript, avoid)
    if r:
        return r
    return _video_ideas_simple(brand, path, an, transcript, avoid)


def _video_ideas_simple(brand: dict, path: str, an: dict, transcript: str = "", avoid: list[str] | None = None) -> dict:
    d = an["duration"]
    frames = _frames(path, [d * 0.1, an["best_t"], d * 0.5, d * 0.85])
    prompt = (f"Acestea sunt cadre dintr-un clip de {d:.0f} secunde (momentul-cheie e la {an['best_t']} s). "
              f"Ce se aude în clip: {transcript[:1500] or '(fără vorbire)'}\n\n{RULES}{_avoid(avoid)}{_angle()}"
              "Răspunde cu JSON: {\"description\": \"ce se vede, pe scurt\", "
              "\"hooks\": [{\"text\": \"...\", \"style\": \"intrebare|curiozitate|afirmatie|numar|provocare\"} x5, stiluri diferite], "
              "\"caption\": \"descriere pentru postare\", \"hashtags\": [\"#...\" x5-8]}")
    r = _ask(_system(brand), frames + [{"type": "text", "text": prompt}])
    if r and r.get("hooks"):
        return r
    return {"description": "", "hooks": _fallback_hooks(brand, avoid) + _fallback_hooks(brand, avoid),
            "caption": "Ce zici, merita? Scrie-ne în comentarii.", "hashtags": brand["hashtags"]}


def photo_ideas(brand: dict, photos: list[str], avoid: list[str] | None = None) -> dict:
    imgs = []
    for p in photos[:6]:
        jpg = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-vf", "scale=640:-2", "-f", "image2", "-c:v", "mjpeg", "-"],
                             capture_output=True).stdout
        if jpg:
            imgs.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                     "data": base64.b64encode(jpg).decode()}})
    prompt = (f"Din aceste {len(imgs)} poze facem un clip TikTok cu mișcare.\n{RULES}{_avoid(avoid)}{_angle()}"
              "JSON: {\"description\": \"...\", \"hooks\": [{\"text\": \"...\", \"style\": \"...\"} x3], "
              "\"lines\": [\"text scurt opțional pe fiecare poză, maxim 6 cuvinte, sau gol\"], "
              "\"caption\": \"...\", \"hashtags\": [\"#...\"]}")
    r = _ask(_system(brand), imgs + [{"type": "text", "text": prompt}])
    if r and r.get("hooks"):
        return r
    return {"hooks": _fallback_hooks(brand, avoid), "lines": [],
            "caption": "Cât crezi că are? Scrie în comentarii.", "hashtags": brand["hashtags"]}


def phrase_script(brand: dict, phrase: str, avoid: list[str] | None = None) -> dict:
    prompt = (f"Fă un clip scurt (15-20 s) din ideea: „{phrase}”.\n{RULES}{_avoid(avoid)}\n"
              "Clipul are hook-ul, apoi 3-5 cadre cu câte o frază scurtă (maxim 10 cuvinte) pe ecran.\n"
              "JSON: {\"hook\": {\"text\": \"...\", \"style\": \"...\"}, \"slides\": [\"...\"], \"caption\": \"...\", \"hashtags\": [\"#...\"]}")
    r = _ask(_system(brand), prompt)
    if r and r.get("slides"):
        return r
    parts = [p.strip() for p in re.split(r"[.!?\n]+", phrase) if p.strip()]
    return {"hook": {"text": parts[0][:60], "style": "afirmatie"}, "slides": parts[1:5] or [phrase[:60]],
            "caption": phrase, "hashtags": brand["hashtags"]}


def data_script(brand: dict, raw: dict) -> dict:
    prompt = (f"Datele de azi din aplicație (JSON brut): {json.dumps(raw, ensure_ascii=False)[:3000]}\n"
              "Fă un clip zilnic de tip „Unde mușcă azi”: hook, apoi 3-4 cadre scurte cu cifrele importante "
              "(nivelul Dunării și tendința, vremea, verdictul pentru pescuit). Folosește DOAR cifrele din date.\n"
              f"{RULES}\nJSON: {{\"hook\": {{\"text\": \"...\", \"style\": \"...\"}}, \"slides\": [\"...\"], \"caption\": \"...\", \"hashtags\": [\"#...\"]}}")
    r = _ask(_system(brand), prompt)
    if r and r.get("slides"):
        return r
    return {"hook": {"text": "Unde mușcă azi în Deltă?", "style": "intrebare"},
            "slides": [f"{k}: {v}" for k, v in list(raw.items())[:4]], "caption": "Datele de azi, din aplicație.",
            "hashtags": brand["hashtags"]}


def post_text(brand: dict, clip_hook: str, fmt: str, description: str, transcript: str,
              my_mentions: list[str], my_hashtags: list[str], previous: str = "") -> dict:
    """Textul postării TikTok: descriere, hashtaguri și mențiuni potrivite cu hook-ul și cu ce se vede în clip.
    Mențiunile se aleg DOAR din lista ta (nu se inventează conturi)."""
    prompt = (f"Clip TikTok, format „{fmt}”. Hook-ul de pe ecran: „{clip_hook}”.\n"
              f"Ce se vede: {description or '(necunoscut)'}\nCe se aude: {transcript[:800] or '(fără vorbire)'}\n"
              f"Hashtagurile preferate ale contului: {' '.join(my_hashtags) or '(niciunul)'}\n"
              f"Conturile pe care le poți menționa (DOAR din lista asta, sau niciunul): {' '.join(my_mentions) or '(niciunul)'}\n"
              + (f"Texte folosite deja, pe care NU le repeta și nu le reformula: {previous}\n" if previous else "") + _angle() +
              "Scrie descrierea postării: 1-3 propoziții scurte, naturale, care continuă hook-ul (nu îl repetă), "
              "plus o întrebare la final care provoacă comentarii. Fără linkuri, fără aplicații, fără promisiuni false.\n"
              "Alege 5-8 hashtaguri: întâi din cele preferate potrivite clipului, apoi câteva specifice (română + engleză).\n"
              "Alege 0-2 mențiuni din listă, doar dacă au legătură cu clipul.\n"
              "JSON: {\"text\": \"...\", \"hashtags\": [\"#...\"], \"mentions\": [\"@...\"]}")
    r = _ask(_system(brand), prompt)
    allowed = {m.lower() for m in my_mentions}
    if r and r.get("text"):
        r["mentions"] = [m for m in r.get("mentions", []) if m.lower() in allowed]
        r["hashtags"] = [h if h.startswith("#") else "#" + h for h in r.get("hashtags", [])][:10]
        return r
    tags = list(dict.fromkeys(my_hashtags + brand["hashtags"]))[:8]
    import random as _r
    q = _r.choice(["Ce ai fi făcut tu?", "Cât crezi că are?", "Ai prins vreodată așa ceva?", "Tu unde pescuiești la crap?",
                   "Pe ce momeală ai fi mers?", "Cât ai fi rezistat?", "Scrie-mi recordul tău 👇", "Noapte sau zi pentru crap?",
                   "Eliberezi sau păstrezi?", "Ce ai schimba la montura mea?"])
    lead = _r.choice(["", "Delta nu dezamăgește. ", "Încă o zi pe apă. ", "Așa se termină răbdarea. ", "Momente care rămân. "])
    _r.shuffle(tags)
    return {"text": f"{lead}{q}".strip(), "hashtags": tags, "mentions": my_mentions[:2]}


def platform_caption(brand: dict, base_caption: str, hashtags: list[str], platform: str) -> str:
    tags = " ".join(hashtags[:8] if platform != "youtube" else hashtags[:3])
    cta = {"tiktok": "", "instagram": "\n\nLink în bio.", "facebook": f"\n\n{brand['cta']}",
           "youtube": f"\n\n{brand['cta']}"}.get(platform, "")
    return f"{base_caption}{cta}\n\n{tags}".strip()


def growth_review(brand: dict, table: list[dict]) -> dict:
    """Primește rezultatele postărilor și spune ce merge, ce nu, și ce să facem mai mult."""
    prompt = ("Rezultatele ultimelor postări (format, stil hook, oră, rețea, vizualizări, aprecieri, comentarii, distribuiri, "
              f"vizionare medie): {json.dumps(table, ensure_ascii=False)[:6000]}\n"
              "Spune pe scurt, în română simplă, ce funcționează și ce nu, și ce să facem săptămâna viitoare. "
              "Bazează-te DOAR pe cifre; dacă sunt prea puține date, spune asta.\n"
              "JSON: {\"summary\": \"2-3 propoziții\", \"do_more\": [\"...\"], \"do_less\": [\"...\"], \"ideas\": [\"idei de clipuri de filmat\"]}")
    return _ask(_system(brand), prompt) or {"summary": "Încă prea puține date. Agentul testează formate și ore diferite.",
                                            "do_more": [], "do_less": [], "ideas": []}
