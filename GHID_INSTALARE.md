# Agenția TikTok Caviar Fishing — ghid de pornire

## Ce face aplicația, singură
1. **Încarci** din telefon clipuri, poze sau o frază.
2. **Montează automat** 3 variante din fiecare clip (Teaser, Moment-cheie, Poveste): găsește momentele vii, taie timpii morți, trece pe vertical 9:16, pune hook în primele 3 secunde, subtitrări în română, bară de progres, final cu „Urmărește pentru mai multe capturi”. Din poze face clip cu mișcare; din fraze face clip cu text peste imaginile tale; din mai multe clipuri ale aceleiași ieșiri face o poveste.
4. **Seara la 20:00** pregătește planul de mâine (implicit 6 clipuri TikTok) și îți trimite notificare.
5. **Tu aprobi** (sau schimbi textul/ora, sau respingi). Nimic nu pleacă fără aprobare.
6. **Publică la oră**, apoi **citește rezultatele** la 6 ore și **învață**: ce format, ce tip de hook, ce durată și ce oră aduc mai multe vizualizări și comentarii. Planurile următoare folosesc mai mult ce merge, dar testează mereu și variante noi (20%).

## 1. Serverul gratuit (Oracle Cloud „Always Free”)
1. Fă cont pe oracle.com/cloud/free (cere card doar pentru verificare).
2. Create Instance → Image: **Ubuntu 24.04** → Shape: **Ampere VM.Standard.A1.Flex, 2 OCPU, 12 GB**. Salvează cheia SSH oferită.
   Dacă apare „Out of capacity”, încearcă mai târziu sau altă zonă (Availability Domain).
3. În Virtual Cloud Network → Security List: adaugă regulă Ingress pentru porturile **80** și **443** (sursa 0.0.0.0/0).
4. Conectează-te la server (Cloud Shell din pagina Oracle, sau `ssh ubuntu@IP`) și rulează:
```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 unzip
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT && sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo usermod -aG docker $USER && newgrp docker
```
5. Ia aplicația de pe GitHub (depozitul privat Caviarfishing/agentie) și pornește-o:
```bash
git clone https://github.com/Caviarfishing/agentie.git && cd agentie
cp .env.example .env && nano .env     # pui parola și adresa
docker compose up -d --build
chmod +x auto_update.sh
(crontab -l 2>/dev/null; echo "7 * * * * $PWD/auto_update.sh") | crontab -
```
Ultima linie face actualizarea automată: o dată pe oră serverul verifică GitHub și se actualizează singur.
La `git clone` îți cere utilizatorul GitHub și un token (GitHub → Settings → Developer settings → Personal access tokens, doar citire pe depozitul agentie).
Adresă gratuită fără domeniu: `IP-ul-tău.nip.io` (ex. `140.238.1.2.nip.io`) — pune-o la `DOMAIN` și `PUBLIC_URL=https://140.238.1.2.nip.io`.

## 2. Pe telefon
Deschide adresa, intră cu parola, apoi din meniul browserului: **Adaugă pe ecranul principal**. Se deschide ca o aplicație.
Notificări: instalează aplicația gratuită **ntfy** și abonează-te la numele pus la `NTFY_TOPIC`.

## 3. Conectările (o singură dată)
| Ce | De unde | Ce pui în .env |
|---|---|---|
| Creierul AI | console.anthropic.com → API Keys (plătești per folosire) | `ANTHROPIC_API_KEY` |
| TikTok | developers.tiktok.com → aplicație cu **Content Posting API** + cerere de audit (până la audit, postările apar private) | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `CAVIAR_TIKTOK_REFRESH` |

Fără TikTok conectat nu se blochează nimic: postarea apare „nepublicată” cu buton de descărcare, ca s-o postezi manual.
După orice schimbare în `.env`: `docker compose up -d`.

## 4. Muzică
Pune melodii fără drepturi de autor (mp3) în `data/music/caviar/`. Agentul le pune încet sub clipurile Moment, Poze și Fraze.

## Fără trimiteri la aplicații
Clipurile și textele sunt doar pentru contul de TikTok: nu pomenesc aplicații, site-uri sau linkuri.
