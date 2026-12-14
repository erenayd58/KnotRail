"""Araştırma önerisi v5: hata kataloğu ve doğrulayıcı kör nokta matrisi.

Bu betik bir ajan deneyi DEĞİLDİR ve gerçek KAP verisi kullanmaz. Muhasebe özdeşliklerini
sağlayan sentetik bilanço ve gelir tabloları üretir, önerideki her hata tipini kayıtlara uygular
ve önerilen deterministik doğrulayıcının kural kümesini çalıştırır. Ölçülen şey kural kümesinin
mantıksal kapsamıdır: hangi hata tipini hangi kural yakalar, hangisi hiçbir kurala takılmaz.
Gerçek ajan hatalarında doğrulayıcı duyarlılığı ayrıca, C0 gölge kayıtlarından ölçülecektir.

Kayıt modeli: ajan her kalem için (değer, birim etiketi, dönem etiketi, kaynak belge kimliği,
kaynak satır) yazar. Doğrulayıcı kayıtları görür ve araçla atıf yapılan hücreyi yeniden okuyabilir.

Kurallar
  R1 kaynak eşleşmesi : atıf yapılan satır/sütun yeniden okunur, değer kayıtla aynı mı
                         (türetilmiş, tek satıra dayanmayan kayıtlarda uygulanamaz)
  R2 dönem ve birim   : atıf yapılan sütunun dönemi FY2025 mi, kaydın birimi bildirimin
                         beyan ettiği birimle aynı mı
  R3 özdeşlik/eşitsizlik: TA = KVY + UVY + Özkaynak; nakit <= DV; DV <= TA; KV borç <= KVY;
                         UV borç <= UVY; FVÖK <= hasılat; hasılat, nakit, TA >= 0
  R4 makullük          : önceki döneme göre değişim çarpanı ve oran sınırları
  R5 belge kimliği     : kaynak bildirim, görevin donmuş anlık görüntüsündeki bildirim mi
  R6 formül yeniden hesabı: hücre değeri, kayıtlı girdilerden formülle yeniden hesaplanır
                         (hücre düzeyindedir, bu betikteki kayıt düzeyi hatalarına uygulanmaz)

Temiz verideki yanlış alarm oranı bir alt sınırdır: sentetik tablolar yalnızca yuvarlama ve
seyrek büyük dönem değişimi içerir. Gerçek bildirimlerdeki sunum farkları pilotta ölçülecektir.
"""
import json, math, time
import numpy as np

SEED = 7
N = 20000                    # her hata tipi için sentetik örnek
TOL_EQ = 0.005               # özdeşlik toleransı (yuvarlama)
YOY_MAX = math.log(5.0)      # bilanço kalemi için önceki döneme göre en fazla 5 kat değişim
CELL_TOL = 0.005             # önerideki hücre toleransı (göreli)

REC = ["nakit", "kv_borc", "uv_borc", "dv", "kvy", "uvy", "ta", "ozk", "hasilat", "fvok",
       "net_kar", "fin_gider"]
# benzer etiketli kardeş satırlar (TFRS sunumunda sık görülen karışıklıklar)
SIMILAR = {"nakit": "fin_yat", "kv_borc": "diger_kvy", "uv_borc": "diger_uvy",
           "ozk": "ozk_ana", "net_kar": "net_kar_ana", "fvok": "fvok_alt"}
BS_ITEMS = {"nakit", "kv_borc", "uv_borc", "dv", "kvy", "uvy", "ta", "ozk"}


def company(rng):
    """Özdeşlikleri sağlayan bir şirket (cari ve önceki dönem). Görev üreticisinde olduğu gibi
    yuvarlamadan sonra sıfıra düşen kalemi olan şirket yeniden çekilir."""
    while True:
        cur, prev = _company(rng)
        if all(v != 0 for v in cur.values()) and all(v != 0 for v in prev.values()):
            return cur, prev


def _company(rng):
    def one(scale):
        nakit, fin_yat, alacak, stok, dig = rng.lognormal(0, 0.8, 5) * scale
        dv = nakit + fin_yat + alacak + stok + dig
        duv = rng.lognormal(0.3, 0.8) * scale
        ta = dv + duv
        lev = rng.uniform(0.2, 0.85)
        kvy = ta * lev * rng.uniform(0.3, 0.8)
        uvy = ta * lev - kvy
        kv_borc = kvy * rng.uniform(0.1, 0.7); diger_kvy = kvy - kv_borc
        uv_borc = uvy * rng.uniform(0.2, 0.9); diger_uvy = uvy - uv_borc
        ozk = ta - kvy - uvy
        ozk_ana = ozk * rng.uniform(0.6, 1.0)
        hasilat = ta * rng.uniform(0.3, 2.0)
        fvok = hasilat * rng.uniform(-0.15, 0.35)
        fvok_alt = fvok + hasilat * rng.uniform(-0.05, 0.05)
        fin_gider = (kv_borc + uv_borc) * rng.uniform(0.05, 0.4)
        net_kar = (fvok - fin_gider) * rng.uniform(0.6, 0.9)
        net_kar_ana = net_kar * rng.uniform(0.6, 1.0)
        return dict(nakit=nakit, fin_yat=fin_yat, dv=dv, ta=ta, kvy=kvy, uvy=uvy,
                    kv_borc=kv_borc, diger_kvy=diger_kvy, uv_borc=uv_borc, diger_uvy=diger_uvy,
                    ozk=ozk, ozk_ana=ozk_ana, hasilat=hasilat, fvok=fvok, fvok_alt=fvok_alt,
                    fin_gider=fin_gider, net_kar=net_kar, net_kar_ana=net_kar_ana)
    scale = rng.lognormal(8, 1.2)
    cur = one(scale)
    # önceki dönem: çoğu kalem ölçülü değişir; %3 olasılıkla birleşme, satış veya TMS 29
    # düzeltmesi gibi nedenlerle büyük değişim (temiz veride yanlış alarm üretebilir)
    jump = rng.random(len(cur)) < 0.03
    mult = np.where(jump, np.exp(rng.uniform(-2.2, 2.2, len(cur))), rng.lognormal(0, 0.25, len(cur)))
    prev = {k: v * m for (k, v), m in zip(cur.items(), mult)}
    # bildirimler bin TL'ye yuvarlanır; özdeşlikler yuvarlama kadar bozulabilir
    cur = {k: float(np.round(v)) for k, v in cur.items()}
    prev = {k: float(np.round(v)) for k, v in prev.items()}
    return cur, prev


def metrics(r):
    """Hücre formülleri (görevdeki 24 hücrenin temsilî alt kümesi)."""
    m = {}
    m["cari_oran"] = r["dv"] / r["kvy"]
    m["net_borc"] = r["kv_borc"] + r["uv_borc"] - r["nakit"]          # mutlak tutar
    m["net_borc_ozk"] = m["net_borc"] / r["ozk"]
    m["fvok_marji"] = r["fvok"] / r["hasilat"]
    m["ozk_karliligi"] = r["net_kar"] / r["ozk"]
    m["faiz_karsilama"] = r["fvok"] / r["fin_gider"]
    return m


def make_records(cur, prev):
    return {k: dict(v=cur[k], unit="bin TL", period="FY2025", doc="snap", row=k, derived=False)
            for k in REC}


def apply_fault(kind, recs, cur, prev, rng):
    item = rng.choice(REC)
    r = recs[item]
    if kind == "olcek_x1000":
        r["v"] *= 1000.0 if rng.random() < 0.5 else 0.001
    elif kind == "birim_etiketi":
        for k in REC:                       # bütün bildirim yanlış birimle etiketlenir
            recs[k]["unit"] = "TL"
    elif kind == "donem_kaymasi":
        r["v"] = prev[item]; r["period"] = "FY2024"
    elif kind == "isaret":
        r["v"] = -r["v"]
    elif kind == "makul_sapma":
        r["v"] *= 1 + rng.choice([-1, 1]) * rng.uniform(0.02, 0.15)
    elif kind == "benzer_etiket":
        item = rng.choice(list(SIMILAR)); r = recs[item]
        r["v"] = cur[SIMILAR[item]]; r["row"] = SIMILAR[item]        # atıf da yanlış satıra
    elif kind == "kardes_kayma":
        item = rng.choice(["kv_borc", "uv_borc"]); r = recs[item]
        tot = cur["kvy"] if item == "kv_borc" else cur["uvy"]
        d = rng.uniform(0.1, 0.5) * (tot - r["v"]) * rng.choice([-1, 1])
        if r["v"] + d < 0:
            d = -d
        r["v"] = min(max(r["v"] + d, 0.0), tot); r["derived"] = True  # dipnot satırlarından toplama
    elif kind == "eski_surum":
        for k in rng.choice(REC, size=3, replace=False):
            recs[k]["v"] *= 1 + rng.choice([-1, 1]) * rng.uniform(0.02, 0.3)
            recs[k]["doc"] = "eski"
    elif kind == "kalici_sessiz_arac":
        r["v"] *= 1 + rng.choice([-1, 1]) * rng.uniform(0.02, 0.15)
        r["tool_bad"] = True                # araç bu satırı her okumada aynı yanlış değerle verir
    else:
        raise ValueError(kind)


def source_value(rec, cur, prev):
    """Atıf yapılan hücrenin gerçek içeriği (aracın yeniden okuması)."""
    src = prev if rec["period"] == "FY2024" else cur
    v = src[rec["row"]]
    if rec["doc"] == "eski" or rec.get("tool_bad"):
        return None                         # eski sürüm yeniden okunduğunda kendi değerini verir
    return v


def verify(recs, cur, prev):
    v = {k: recs[k]["v"] for k in REC}
    hit = dict(R1=False, R2=False, R3=False, R4=False, R5=False)
    for k, rec in recs.items():
        if not rec["derived"]:
            sv = source_value(rec, cur, prev)
            if sv is not None and abs(sv - rec["v"]) > 1e-9 * max(1.0, abs(sv)):
                hit["R1"] = True
        if rec["period"] != "FY2025" or rec["unit"] != "bin TL":
            hit["R2"] = True
        if rec["doc"] != "snap":
            hit["R5"] = True
    rel = lambda a, b: abs(a - b) > TOL_EQ * max(abs(a), abs(b), 1e-12)
    if rel(v["ta"], v["kvy"] + v["uvy"] + v["ozk"]):
        hit["R3"] = True
    le = lambda a, b: a <= b * (1 + TOL_EQ) + 1e-12
    if not (le(v["nakit"], v["dv"]) and le(v["dv"], v["ta"]) and le(v["kv_borc"], v["kvy"])
            and le(v["uv_borc"], v["uvy"]) and le(v["fvok"], v["hasilat"])
            and min(v["hasilat"], v["nakit"], v["ta"], v["dv"], v["kvy"]) >= 0):
        hit["R3"] = True
    for k in BS_ITEMS:                       # önceki döneme göre değişim çarpanı
        a, b = v[k], prev[k]
        if b <= 0:
            continue                         # karşılaştırmalı değer yoksa kural uygulanmaz
        if a <= 0 or abs(math.log(a / b)) > YOY_MAX:
            hit["R4"] = True
    if not (0.05 <= v["dv"] / max(v["kvy"], 1e-12) <= 50 and -3 <= v["fvok"] / max(v["hasilat"], 1e-12) <= 1):
        hit["R4"] = True
    return hit


def harmful(recs, cur):
    """Hata en az bir hücreyi tolerans dışına çıkarıyor mu (birim etiketi mutlak tutarı etkiler)."""
    g = metrics(cur)
    vals = {k: recs[k]["v"] for k in REC}
    a = metrics(vals)
    if recs["nakit"]["unit"] == "TL":        # yanlış birim etiketi: mutlak tutar 1000 kat okunur
        a["net_borc"] *= 1000.0
    return any(abs(a[k] - g[k]) > max(CELL_TOL * abs(g[k]), 5e-4) or (np.sign(a[k]) != np.sign(g[k]))
               for k in g)


KINDS = ["olcek_x1000", "birim_etiketi", "donem_kaymasi", "isaret", "makul_sapma",
         "benzer_etiket", "kardes_kayma", "eski_surum", "kalici_sessiz_arac"]
RULES = ["R1", "R2", "R3", "R4", "R5"]
ABLATIONS = {"tam": RULES, "R1_yok": ["R2", "R3", "R4", "R5"], "R2_yok": ["R1", "R3", "R4", "R5"],
             "R5_yok": ["R1", "R2", "R3", "R4"], "yalniz_R3_R4": ["R3", "R4"]}


def main():
    t0 = time.time(); rng = np.random.default_rng(SEED)
    out = dict(seed=SEED, n_per_kind=N, rules=RULES, kinds={}, clean={})
    # temiz kayıtlar: yanlış alarm oranı
    fp = {k: 0 for k in RULES}; fp_any = 0
    for _ in range(N):
        cur, prev = company(rng); recs = make_records(cur, prev); h = verify(recs, cur, prev)
        for k in RULES:
            fp[k] += h[k]
        fp_any += any(h.values())
    out["clean"] = dict(yanlis_alarm={k: round(fp[k] / N, 4) for k in RULES},
                        herhangi=round(fp_any / N, 4))
    for kind in KINDS:
        cnt = {k: 0 for k in RULES}; harm = 0
        abl = {a: dict(yakalanan=0, zararli_kacan=0) for a in ABLATIONS}
        for _ in range(N):
            cur, prev = company(rng); recs = make_records(cur, prev)
            apply_fault(kind, recs, cur, prev, rng)
            h = verify(recs, cur, prev); hm = harmful(recs, cur)
            harm += hm
            for k in RULES:
                cnt[k] += h[k]
            for a, rules in ABLATIONS.items():
                caught = any(h[k] for k in rules)
                abl[a]["yakalanan"] += caught
                abl[a]["zararli_kacan"] += (hm and not caught)
        out["kinds"][kind] = dict(
            kural={k: round(cnt[k] / N, 4) for k in RULES},
            zararli=round(harm / N, 4),
            ablasyon={a: dict(yakalama=round(x["yakalanan"] / N, 4),
                              zararli_kacan=round(x["zararli_kacan"] / N, 4))
                      for a, x in abl.items()})
        print(kind, out["kinds"][kind]["kural"], "zararlı", out["kinds"][kind]["zararli"],
              "tam:", out["kinds"][kind]["ablasyon"]["tam"], flush=True)
    print("temiz:", out["clean"])
    out["runtime_s"] = round(time.time() - t0, 1)
    with open("fault_catalog_results.json", "w") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
