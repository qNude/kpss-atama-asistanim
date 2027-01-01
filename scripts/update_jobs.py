import json, re, time
from datetime import datetime, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

SOURCES = [
    ("https://kadroradari.com.tr/bolum/makine-onlisans", "Makine / tekniker"),
    ("https://kadroradari.com.tr/nitelik/3001", "Genel ön lisans"),
]
HEADERS = {"User-Agent": "KPSSAtamaAsistanim/1.0 (public recruitment listing index)"}

def text(el):
    return " ".join(el.stripped_strings) if el else ""

def find_date(value):
    m = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", value or "")
    if not m: return ""
    try: return datetime.strptime(m.group(1), "%d.%m.%Y").date().isoformat()
    except ValueError: return ""

def category_for(title):
    t = (title or "").lower()
    if any(x in t for x in ("zabıta", "itfaiye", "belediye")): return "belediye"
    if any(x in t for x in ("tcdd", "tren", "makine", "tekniker", "teknisyen")): return "teknik"
    return "genel"

def scrape_detail(url, fallback_title, fallback_agency, default_category):
    res = requests.get(url, headers=HEADERS, timeout=25)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")
    title = text(soup.find("h1")) or fallback_title
    body = text(soup.find("main") or soup.body)
    official = ""
    for a in soup.find_all("a", href=True):
        label = text(a).lower()
        href = urljoin(url, a["href"])
        if "resmî ilana git" in label or "resmi ilana git" in label or "ilan metnini aç" in label:
            if "kadroradari.com.tr" not in href:
                official = href
                break
    dates = re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", body)
    deadline = find_date(dates[0]) if dates else ""
    city = ""
    for line in body.split("  "):
        if any(x in line for x in ("Hatay", "Gaziantep", "Osmaniye", "Adana", "Kilis")):
            city = line[:100]
            break
    kpss = ""
    m = re.search(r"KPSS\s*(P\d+)", body, re.I)
    if m: kpss = "KPSS " + m.group(1).upper()
    cutoff = ""
    m = re.search(r"KPSS[^.]{0,60}?(?:en az|taban|\+)?\s*(\d{2}(?:[,.]\d{1,2})?)", body, re.I)
    if m: cutoff = m.group(1).replace(",", ".")
    degree = "Ön lisans" if "ön lisans" in body.lower() or "önlisans" in body.lower() else ""
    return {
        "job": title[:180], "agency": fallback_agency[:140], "city": city or "Türkiye geneli / il bazlı kontrol",
        "category": category_for(title) if default_category == "genel" else default_category,
        "type": kpss or "Belirtilmemiş", "cutoff": cutoff, "deadline": deadline,
        "url": official or url, "sourceUrl": url,
        "requirement": "", "details": body[:2200], "degree": degree,
        "source": "Kadro Radarı (resmî kaynak bağlantılı derleme)", "checkedAt": datetime.now(timezone.utc).isoformat()
    }

def main():
    out, seen = [], set()
    for page, label in SOURCES:
        r = requests.get(page, headers=HEADERS, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("table tr"):
            cells = row.find_all(["td", "th"])
            links = row.find_all("a", href=True)
            if len(cells) < 2 or not links: continue
            detail_url = urljoin(page, links[-1]["href"])
            if "/ilan/" not in detail_url or detail_url in seen: continue
            seen.add(detail_url)
            row_text = text(row)
            title = text(links[-1])
            agency = text(links[0]) or "Kamu kurumu"
            try:
                item = scrape_detail(detail_url, title, agency, "teknik" if "makine" in page else "genel")
                item["sourceCategory"] = label
                if not item["deadline"]:
                    item["deadline"] = find_date(row_text)
                out.append(item)
                time.sleep(0.4)
            except Exception as e:
                out.append({
                    "job": title[:180], "agency": agency[:140], "city": "İlan detayından kontrol edilmeli",
                    "category": "teknik" if "makine" in page else "genel",
                    "type": "Belirtilmemiş", "cutoff": "", "deadline": find_date(row_text),
                    "url": detail_url, "sourceUrl": detail_url, "requirement": "",
                    "details": "İlan özeti kaynaktan alınamadı. Resmî ilan bağlantısını açıp şartları kontrol edin.",
                    "degree": "Ön lisans" if "makine" in page or "3001" in page else "",
                    "source": "Kadro Radarı (resmî kaynak bağlantılı derleme)",
                    "checkedAt": datetime.now(timezone.utc).isoformat()
                })
    payload = {"updatedAt": datetime.now(timezone.utc).isoformat(), "sourcePages": [x[0] for x in SOURCES], "count": len(out), "jobs": out}
    with open("jobs.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Wrote {len(out)} job listings")

if __name__ == "__main__":
    main()
