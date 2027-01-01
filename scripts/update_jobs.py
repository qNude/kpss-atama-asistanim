import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# Primary public recruitment notice portal. Listings are linked back to their
# original notice page; the portal is not treated as the hiring authority.
SOURCES = [(f"https://www.ilan.gov.tr/ilan/kategori/44/kamu-personel-alim-ve-sinavlari?Rumeli=&currentPage={page}", f"ilan.gov.tr - Kamu personel alım ve sınavları (sayfa {page + 1})") for page in range(0, 10)]
SOURCE_REGISTRY = [
    {"name": "Cumhurbaşkanlığı Strateji ve Bütçe Başkanlığı Kamu İlanları", "url": "https://kamuilan.sbb.gov.tr/", "group": "KPSS ve kurum alımları"},
    {"name": "İlan.gov.tr kamu personel alımları", "url": "https://www.ilan.gov.tr/ilan/kategori/44/kamu-personel-alim-ve-sinavlari", "group": "KPSS ve kurum alımları"},
    {"name": "Kariyer Kapısı Kamu İşe Alım", "url": "https://isealimkariyerkapisi.cbiko.gov.tr/", "group": "Kurum ve özel şartlı alımlar"},
    {"name": "ÖSYM", "url": "https://www.osym.gov.tr/", "group": "KPSS merkezi yerleştirme"},
    {"name": "İŞKUR", "url": "https://www.iskur.gov.tr/", "group": "Kamu işçisi"},
    {"name": "Polis Akademisi", "url": "https://www.pa.edu.tr/", "group": "Polis ve bekçi"},
    {"name": "Jandarma Personel Temin", "url": "https://personeltemin.jandarma.gov.tr/", "group": "Jandarma ve askerî alımlar"},
    {"name": "MSB Personel Temin", "url": "https://personeltemin.msb.gov.tr/", "group": "Askerî personel"},
    {"name": "Ceza ve Tevkifevleri Genel Müdürlüğü", "url": "https://cte.adalet.gov.tr/", "group": "İnfaz koruma ve adalet"},
    {"name": "Yerel Yönetimler Genel Müdürlüğü", "url": "https://yerelyonetimler.csb.gov.tr/", "group": "Belediye kadroları"},
    {"name": "Resmî Gazete", "url": "https://www.resmigazete.gov.tr/", "group": "Resmî duyurular"},
]
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; KamuIlanlariAsistani/1.0; public listing index)"}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
TODAY = datetime.now(timezone.utc).date()


def clean(el):
    return " ".join(el.stripped_strings) if el else ""


def track_for(value):
    t = (value or "").casefold()
    special_terms = ("polis", "pomem", "paem", "bekçi", "bekci", "uzman erbaş", "uzman erbas", "sözleşmeli er", "sozlesmeli er", "subay", "astsubay", "jandarma", "sahil güvenlik", "infaz koruma", "ceza infaz", "itfaiye eri", "zabıta memuru", "zabita memuru")
    return "other" if any(term in t for term in special_terms) else "kpss"


def other_category_for(value):
    t = (value or "").casefold()
    if any(x in t for x in ("polis", "pomem", "paem", "bekçi", "bekci")):
        return "guvenlik"
    if any(x in t for x in ("uzman erbaş", "uzman erbas", "sözleşmeli er", "sozlesmeli er", "subay", "astsubay", "jandarma", "sahil güvenlik")):
        return "askeri"
    if any(x in t for x in ("infaz koruma", "ceza infaz")):
        return "adalet"
    if any(x in t for x in ("itfaiye", "zabıta", "zabita")):
        return "belediye"
    return "diger"


def category_for(value):
    t = (value or "").casefold()
    if any(x in t for x in ("hemşire", "ebe", "sağlık", "doktor", "tabip", "paramedik", "laborant", "eczacı", "fizyoterap")):
        return "saglik"
    if any(x in t for x in ("öğretmen", "eğitim", "akademik", "öğretim üyesi", "öğretim görevlisi", "araştırma görevlisi")):
        return "egitim"
    if any(x in t for x in ("zabıta", "itfaiye", "belediye", "mahalli idare")):
        return "belediye"
    if any(x in t for x in ("tcdd", "tren", "ulaştırma", "makine", "tekniker", "teknisyen", "mühendis", "teknoloji", "bilişim", "yazılım")):
        return "teknik"
    if any(x in t for x in ("büro", "memur", "veri hazırlama", "bilgisayar işletmeni", "şoför", "koruma", "güvenlik", "infaz")):
        return "genel"
    return "genel"


def parse_date(value):
    if not value:
        return ""
    for fmt, pattern in [
        ("%d.%m.%Y", r"\b\d{2}\.\d{2}\.\d{4}\b"),
        ("%d/%m/%Y", r"\b\d{2}/\d{2}/\d{4}\b"),
    ]:
        m = re.search(pattern, value)
        if m:
            try:
                return datetime.strptime(m.group(), fmt).date().isoformat()
            except ValueError:
                pass
    return ""


def extract_deadline(body):
    # Only take dates explicitly associated with a closing/deadline phrase.
    patterns = [
        r"(?:son\s+başvuru|başvuruların?\s+son\s+günü|başvuru\s+süresi\s+sonu)[^0-9]{0,45}(\d{2}[./]\d{2}[./]\d{4})",
        r"(\d{2}[./]\d{2}[./]\d{4})[^.]{0,45}(?:son\s+başvuru|son\s+gün)",
    ]
    for pattern in patterns:
        m = re.search(pattern, body, re.I)
        if m:
            value = parse_date(m.group(1))
            if value:
                return value
    return ""


def degree_for(body):
    t = (body or "").casefold()
    found = [label for terms, label in [
        (("ortaöğretim", "lise mezunu"), "Ortaöğretim"),
        (("ön lisans", "önlisans"), "Ön lisans"),
        (("lisans mezunu", "lisans düzey"), "Lisans"),
    ] if any(term in t for term in terms)]
    return " / ".join(found)


def collect_links(page, soup):
    found = {}
    for a in soup.find_all("a", href=True):
        title = clean(a)
        url = urljoin(page, a["href"].strip())
        parsed = urlparse(url)
        if parsed.netloc not in ("www.ilan.gov.tr", "ilan.gov.tr"):
            continue
        path = parsed.path
        if not path.startswith("/ilan/") or "/kategori/" in path or "/arama" in path:
            continue
        if not title:
            title = clean(a.parent)
        if not title:
            title = clean(a.find_parent(["tr", "article", "li", "div"]))
        if len(title) < 8:
            continue
        found[url.split("?")[0]] = title[:220]
    return found.items()


def scrape_detail(url, fallback_title):
    response = SESSION.get(url, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    title = clean(soup.find("h1")) or fallback_title
    main = soup.find("main") or soup.find("article") or soup.body
    body = clean(main)
    if len(body) < 80:
        body = clean(soup.body)

    # Keep the portal detail page as the source. The notice itself may link to
    # a separate application system; never guess that destination.
    agency = ""
    for candidate in soup.select("h2, h3, strong, b"):
        value = clean(candidate)
        if value and any(word in value.casefold() for word in ("bakanlığı", "başkanlığı", "üniversitesi", "belediye", "genel müdürlüğü", "rektörlüğü")):
            agency = value[:160]
            break
    if not agency:
        agency = "İlan metninden kontrol edilmeli"

    kpss_match = re.search(r"KPSS\s*(P\s*\d+)", body, re.I)
    kpss_type = "KPSS " + re.sub(r"\s+", "", kpss_match.group(1)).upper() if kpss_match else "Belirtilmemiş"
    city = "İlan metninden kontrol edilmeli"
    city_match = re.search(r"(?:görev\s+yeri|çalışma\s+yeri|istihdam\s+yeri)\s*[:：-]?\s*([A-ZÇĞİÖŞÜ][^.;]{2,70})", body, re.I)
    if city_match:
        city = city_match.group(1).strip()[:90]

    return {
        "job": title[:180],
        "agency": agency,
        "city": city,
        "category": category_for(title + " " + body[:1800]),
        "track": track_for(title + " " + body[:1800]),
        "otherCategory": other_category_for(title + " " + body[:1800]),
        "type": kpss_type,
        "cutoff": "",
        "deadline": extract_deadline(body),
        "url": url,
        "sourceUrl": url,
        "requirement": "",
        "details": body[:3000],
        "degree": degree_for(body),
        "source": "ilan.gov.tr - Kamu personel alım ve sınavları",
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }


def add_known_osym_notices(out):
    notice_url = "https://www.osym.gov.tr/kpss-20263-saglik-bakanliginin-sozlesmeli-personel-pozisyonlarina-yerlestirme-yapmak-icin-adaylardan-tercih-alinmasi-20261230092040714"
    table_lisans = "https://dokuman.osym.gov.tr/web/2026/12/tablo-3-9q439x-29124654.pdf"
    table_lise = "https://dokuman.osym.gov.tr/web/2026/12/tablo-1-orj7s2-29124503.pdf"
    now = datetime.now(timezone.utc).isoformat()

    out.append({
        "job": "KPSS-2026/3 Sağlık Bakanlığı genel tercih duyurusu",
        "agency": "ÖSYM / Sağlık Bakanlığı",
        "city": "Türkiye geneli",
        "category": "saglik",
        "track": "kpss",
        "type": "KPSS P3 / P93 / P94 - öğrenim düzeyine göre",
        "cutoff": "",
        "deadline": "2027-01-07",
        "url": notice_url,
        "sourceUrl": notice_url,
        "requirement": "Adaylar yalnızca mezuniyet düzeyine ve nitelik kodlarına uyan pozisyonları tercih edebilir.",
        "details": "KPSS-2026/3 Sağlık Bakanlığı tercih duyurusu. Bu genel duyuru, tek başına belirli bir unvana başvuru hakkı vermez; ilgili tablo ve nitelik kodu kontrol edilmelidir.",
        "degree": "",
        "source": "ÖSYM resmi duyurusu",
        "checkedAt": now,
    })

    # Individual examples copied from the official ÖSYM placement tables.
    # These are real preference rows, not an estimate of the candidate's
    # placement chance. All special conditions remain in the official guide.
    lisans_rows = [
        ("303010815", "T.C. Sağlık Bakanlığı Emirdağ Devlet Hastanesi", "Afyonkarahisar", 1),
        ("303010822", "T.C. Sağlık Bakanlığı Dinar Devlet Hastanesi", "Afyonkarahisar", 1),
        ("303010829", "T.C. Sağlık Bakanlığı Bolvadin Dr. Halil İbrahim Özsoy Devlet Hastanesi", "Afyonkarahisar", 1),
        ("303010836", "T.C. Sağlık Bakanlığı Şuhut Devlet Hastanesi", "Afyonkarahisar", 1),
        ("303010843", "T.C. Sağlık Bakanlığı Çobanlar İlçe Devlet Hastanesi", "Afyonkarahisar", 2),
        ("303020335", "T.C. Sağlık Bakanlığı Marmara Üniversitesi Pendik Eğitim ve Araştırma Hastanesi", "İstanbul", 182),
        ("303020342", "T.C. Sağlık Bakanlığı Sancaktepe Şehit Prof. Dr. İlhan Varank Eğitim ve Araştırma Hastanesi", "İstanbul", 269),
        ("303020349", "T.C. Sağlık Bakanlığı İstanbul Haydarpaşa Numune Eğitim ve Araştırma Hastanesi", "İstanbul", 56),
        ("303020356", "T.C. Sağlık Bakanlığı Ümraniye Eğitim ve Araştırma Hastanesi", "İstanbul", 69),
        ("303020363", "T.C. Sağlık Bakanlığı Bakırköy Dr. Sadi Konuk Devlet Hastanesi", "İstanbul", 358),
    ]
    for code, agency, city, count in lisans_rows:
        out.append({
            "job": f"Hemşire - {count} kontenjan · ÖSYM kodu {code}",
            "agency": agency,
            "city": city,
            "category": "saglik",
            "track": "kpss",
            "type": "KPSS P3",
            "cutoff": "",
            "deadline": "2027-01-07",
            "url": table_lisans,
            "sourceUrl": table_lisans,
            "requirement": "4605 nitelik kodu: Hemşirelik ve kılavuzda sayılan ilgili lisans programlarından mezuniyet. Tam koşulu kılavuzdan doğrula.",
            "details": f"KPSS-2026/3 Sağlık Bakanlığı lisans tablosundaki hemşire pozisyonu. ÖSYM tercih kodu: {code}. Kontenjan: {count}. Öğrenim düzeyi: Lisans. Puan türü: KPSS P3. Aranan nitelik kodu: 4605. 74 puanla yerleşme garantisi yoktur; taban puan bu tercih döneminde önceden bilinmez.",
            "degree": "Lisans",
            "source": "ÖSYM KPSS-2026/3 Tablo-3",
            "checkedAt": now,
        })

    out.append({
        "job": "Hemşire - 22 kontenjan · ÖSYM kodu 103015330",
        "agency": "T.C. Sağlık Bakanlığı Siirt Eğitim ve Araştırma Hastanesi",
        "city": "Siirt",
        "category": "saglik",
        "track": "kpss",
        "type": "KPSS P94",
        "cutoff": "",
        "deadline": "2027-01-07",
        "url": table_lise,
        "sourceUrl": table_lise,
        "requirement": "2125 nitelik kodu: ilgili hemşirelik / ebelik-hemşirelik / sağlık memurluğu ortaöğretim alan ve dalı.",
        "details": "KPSS-2026/3 Sağlık Bakanlığı ortaöğretim tablosundaki hemşire pozisyonu. ÖSYM tercih kodu 103015330. Kontenjan 22. Öğrenim düzeyi Ortaöğretim. Puan türü KPSS P94. Nitelik kodu 2125.",
        "degree": "Ortaöğretim",
        "source": "ÖSYM KPSS-2026/3 Tablo-1",
        "checkedAt": now,
    })



def add_gibtu_technical_notice(out):
    """Verified official 31 Dec 2026 GIBTU KPSS(B) recruitment notice."""
    notice = "https://www.ilan.gov.tr/ilan/2345778/kamu-akademik-personel-kamu-personel-alim-ve-sinavlari-gaziantep-islam-bilim-ve-teknoloji-universitesi-rektorlugu"
    university = "Gaziantep İslam Bilim ve Teknoloji Üniversitesi"
    deadline = "2027-01-14"
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        {
            "job": "Makine Mühendisi (1 kadro)", "agency": university, "city": "Gaziantep",
            "category": "teknik", "track": "kpss", "otherCategory": "diger", "type": "KPSS P3",
            "cutoff": "", "deadline": deadline, "url": notice, "sourceUrl": notice,
            "requirement": "Erkek aday; Makine Mühendisliği lisans mezunu; 2026 KPSS P3 en az 60; başvuru bitiminde 35 yaşını bitirmemiş olmak.",
            "details": "İlan kodu MH1. 1 kişi. Makine Mühendisliği lisans mezuniyeti zorunludur. 2026 KPSS P3 en az 60. Erkek aday ve 35 yaş şartı vardır. Başvuru 14.01.2027 saat 13.00'te sona erer.",
            "degree": "Lisans", "source": "İlan.gov.tr / GİBTÜ resmî ilanı", "checkedAt": now,
        },
        {
            "job": "Bilgisayar Programcılığı Teknikeri (1 kadro)", "agency": university, "city": "Gaziantep",
            "category": "teknik", "track": "kpss", "otherCategory": "diger", "type": "KPSS P93",
            "cutoff": "", "deadline": deadline, "url": notice, "sourceUrl": notice,
            "requirement": "Erkek aday; Bilgisayar Programcılığı ön lisans mezunu; mezuniyet sonrası alanında 2 yıl deneyim (meslek kodlu SGK hizmet dökümü); 2026 KPSS P93 en az 60; 35 yaş şartı.",
            "details": "İlan kodu TK4. 1 kişi. Bilgisayar Programcılığı ön lisans mezuniyeti ve mezuniyet sonrası alanda 2 yıl deneyim zorunludur. 2026 KPSS P93 en az 60. Erkek aday ve 35 yaş şartı vardır. Makine Teknikerliği mezuniyeti bu bölüm şartını karşılamaz. Başvuru 14.01.2027 saat 13.00'te sona erer.",
            "degree": "Ön lisans", "source": "İlan.gov.tr / GİBTÜ resmî ilanı", "checkedAt": now,
        },
        {
            "job": "İnşaat Teknolojisi Teknisyeni (1 kadro)", "agency": university, "city": "Gaziantep",
            "category": "teknik", "track": "kpss", "otherCategory": "diger", "type": "KPSS P94",
            "cutoff": "", "deadline": deadline, "url": notice, "sourceUrl": notice,
            "requirement": "Erkek aday; İnşaat Teknolojisi alanı/dallarından ortaöğretim mezunu; 2026 KPSS P94 en az 60; 35 yaş şartı; vardiya olabilir.",
            "details": "İlan kodu TN1. 1 kişi. İnşaat Teknolojisi alanı ve dallarından ortaöğretim mezuniyeti zorunludur. 2026 KPSS P94 en az 60. Erkek aday ve 35 yaş şartı vardır; vardiyalı çalışma uygulanabilir. Başvuru 14.01.2027 saat 13.00'te sona erer.",
            "degree": "Ortaöğretim", "source": "İlan.gov.tr / GİBTÜ resmî ilanı", "checkedAt": now,
        },
    ]
    if not any(x.get("sourceUrl") == notice for x in out):
        out.extend(rows)

def check_source_registry():
    results = []
    for source in SOURCE_REGISTRY:
        item = dict(source)
        try:
            response = SESSION.get(source["url"], timeout=20, allow_redirects=True)
            item["httpStatus"] = response.status_code
            item["reachable"] = response.ok
            item["checkedAt"] = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            item["httpStatus"] = None
            item["reachable"] = False
            item["error"] = str(exc)[:240]
            item["checkedAt"] = datetime.now(timezone.utc).isoformat()
        results.append(item)
    return results


def main():
    out, seen = [], set()
    errors = []
    source_status = check_source_registry()
    add_known_osym_notices(out)
    add_gibtu_technical_notice(out)
    for page, label in SOURCES:
        try:
            response = SESSION.get(page, timeout=35)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            links = list(collect_links(page, soup))
            print(label, "status", response.status_code, "anchors", len(soup.find_all("a", href=True)), "discovered", len(links))
            for url, title in links:
                if url in seen:
                    continue
                seen.add(url)
                try:
                    item = scrape_detail(url, title)
                    if item["deadline"] and item["deadline"] < TODAY.isoformat():
                        continue
                    item["sourceCategory"] = label
                    out.append(item)
                    time.sleep(0.25)
                except Exception as exc:
                    errors.append(f"{url}: {exc}")
        except Exception as exc:
            errors.append(f"{page}: {exc}")

    # Stable ordering: notices with a known upcoming deadline first.
    out.sort(key=lambda item: (item["deadline"] or "9999-12-31", item["job"].casefold()))
    payload = {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "sourcePages": [page for page, _ in SOURCES],
        "sourceRegistry": source_status,
        "sourceCheckSummary": {"checked": len(source_status), "reachable": sum(1 for x in source_status if x.get("reachable"))},
        "count": len(out),
        "jobs": out,
        "coverageNote": "Bu akış ilan.gov.tr kamu personel alım kategorisinden derlenir. Bütün kurumların tüm ilanlarını kapsadığı garanti edilmez; başvuru şartları ve başvuru adresi kurumun resmî metninden doğrulanmalıdır.",
        "errors": errors[:20],
    }
    with open("jobs.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Wrote {len(out)} active/undated public notice records; {len(errors)} collection errors")


if __name__ == "__main__":
    main()
