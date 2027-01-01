import json, re, time
from datetime import datetime, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
import pdfplumber

BASE = "https://www.osym.gov.tr"
# Official ÖSYM result pages. The importer discovers the three level-specific
# minimum/maximum PDFs from each page instead of hard-coding temporary filenames.
RESULT_PAGES = [
 "kpss20221-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20222-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20231-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20232-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20241-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20242-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20251-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
 "kpss20252-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclari-aciklandi",
 "kpss-20261-bazi-kamu-kurum-ve-kuruluslarinin-kadro-ve-pozisyonlarina-yerlestirme-sonuclari-aciklandi",
 "kpss-20262-bazi-kamu-kurum-ve-kuruluslarin-kadro-ve-pozisyonlarina-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
]
LEVELS = {"LİSANS":"Lisans","LISANS":"Lisans","ÖN LİSANS":"Ön lisans","ON LISANS":"Ön lisans","ORTAÖĞRETİM":"Ortaöğretim"}
S = requests.Session()
S.headers.update({"User-Agent":"Mozilla/5.0 KPSSAtamaAsistani historical data importer"})
def norm(s): return re.sub(r"\s+"," ",str(s or "")).strip()
def score(s):
    """Parse score cells only; integer placement codes are handled separately."""
    raw=norm(s).replace(" ", "")
    if not raw or not re.fullmatch(r"\d{1,3}[,.]\d{2,6}|\d{1,3}", raw):
        return None
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None
def main():
    records=[]; errors=[]; sources=[]
    for slug in RESULT_PAGES:
        page=BASE+"/"+slug
        try:
            r=S.get(page,timeout=35); r.raise_for_status()
            soup=BeautifulSoup(r.text,"html.parser")
            title=norm(soup.title.get_text(" ",strip=True) if soup.title else slug)
            period_match=re.search(r"KPSS[- ]?(20\d{2})[/ -](\d+)",title+" "+slug,re.I)
            compact_match=re.search(r"kpss[- ]?(20\d{2})/?([1-9])",slug,re.I)
            if period_match:
                period="KPSS-"+period_match.group(1)+"/"+period_match.group(2)
            elif compact_match:
                period="KPSS-"+compact_match.group(1)+"/"+compact_match.group(2)
            else:
                period=slug[:10]
            pdfs={}
            for a in soup.find_all("a",href=True):
                href=urljoin(page,a["href"]); label=norm(a.get_text(" ",strip=True)).upper()
                if ".PDF" not in href.upper(): continue
                for key,level in LEVELS.items():
                    if key in label: pdfs[level]=href
            # Some result pages expose PDF links with only filenames; infer level from filename.
            for a in soup.find_all("a",href=True):
                href=urljoin(page,a["href"]); h=href.lower()
                if ".pdf" not in h: continue
                if "lisans" in h and "önlisans" not in h and "onlisans" not in h: pdfs.setdefault("Lisans",href)
                elif "onlisans" in h or "on-lisans" in h or "on_lisans" in h: pdfs.setdefault("Ön lisans",href)
                elif "ortaogretim" in h or "ortaogret" in h: pdfs.setdefault("Ortaöğretim",href)
            for level,url in pdfs.items():
                try:
                    pdf=S.get(url,timeout=60); pdf.raise_for_status()
                    import io
                    with pdfplumber.open(io.BytesIO(pdf.content)) as doc:
                        for page_no,p in enumerate(doc.pages,1):
                            tables=p.extract_tables() or []
                            for table in tables:
                                for row in table:
                                    cells=[norm(c) for c in (row or [])]
                                    if len(cells)<7: continue
                                    joined=" ".join(cells).upper()
                                    if "EN KÜÇÜK" in joined or "KADRO" in joined and "KURUM" in joined: continue
                                    # Rows contain placement code, institution/location, title,
                                    # quota/placed/vacant and minimum/maximum scores.
                                    code=cells[0]
                                    if not re.fullmatch(r"\d{8,12}",code): continue
                                    institution=cells[1] if len(cells)>1 else ""
                                    job=cells[2] if len(cells)>2 else ""
                                    # Ignore the placement code; parse numeric columns after title.
                                    nums=[(i,score(c)) for i,c in enumerate(cells[3:],3) if score(c) is not None]
                                    if len(nums)<2: continue
                                    minscore,maxscore=nums[-2][1],nums[-1][1]
                                    if minscore is None or maxscore is None or not (40<=minscore<=100 and 40<=maxscore<=100): continue
                                    leading=[v for _,v in nums[:-2]]
                                    quota=leading[0] if len(leading)>0 else None
                                    placed=leading[1] if len(leading)>1 else None
                                    vacant=leading[2] if len(leading)>2 else None
                                    loc=re.search(r"/\s*([^/]+?)\s*/\s*(?:MERKEZ|TAŞRA|TASRA)",institution,re.I)
                                    if not loc:
                                        loc=re.search(r"/\s*([^/]+?)\s*$",institution,re.I)
                                    city=norm(loc.group(1)).title() if loc else ""
                                    records.append({"period":period,"year":int(period[5:9]) if re.search(r"20\d{2}",period) else None,
                                      "degree":level,"scoreType":{"Lisans":"KPSS P3","Ön lisans":"KPSS P93","Ortaöğretim":"KPSS P94"}[level],
                                      "placementCode":code,"institutionLocation":institution,"city":city,"title":job,
                                      "quota":quota,"placed":placed,"vacant":vacant,"minScore":minscore,"maxScore":maxscore,
                                      "qualificationCodes":[],"qualificationMatch":"not_joined",
                                      "sourceUrl":url,"sourcePage":page,"page":page_no})
                    sources.append({"period":period,"degree":level,"url":url,"status":"parsed"})
                except Exception as e: errors.append({"url":url,"error":str(e)[:300]})
                time.sleep(.2)
        except Exception as e: errors.append({"url":page,"error":str(e)[:300]})
    # Deduplicate exact row/page duplicates while preserving source provenance.
    unique={ (x["period"],x["degree"],x["placementCode"]):x for x in records }
    rows=list(unique.values())
    rows.sort(key=lambda x:(x["year"] or 0,x["period"],x["degree"],x["city"],x["title"]))
    out={"schemaVersion":2,"generatedAt":datetime.now(timezone.utc).isoformat(),
         "coverage":"ÖSYM merkezi yerleştirme sonuçlarının yayımlanmış en küçük/en büyük puan tabloları. Kurum bazlı sözleşmeli yerleştirmeler yalnızca listelenen resmi sayfalarda bulunduğu ölçüde kapsanır.",
         "recordsCount":len(rows),"periods":sorted(set(x["period"] for x in rows)),
         "qualificationNote":"Sonuç tablolarında her zaman nitelik kodu bulunmaz. Bu alan tercih kılavuzlarıyla ayrı eşleştirilmeden tam bölüm eşleşmesi varsayılmaz.",
         "sources":sources,"errors":errors[:100],"records":rows}
    with open("history.json","w",encoding="utf-8") as f: json.dump(out,f,ensure_ascii=False,indent=2)
    print("Historical records:",len(rows),"periods:",out["periods"],"errors:",len(errors))
if __name__=="__main__": main()
