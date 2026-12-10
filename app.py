import os
import re
import json
import uuid
import threading
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, render_template, request, jsonify, Response, make_response
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RUTA_ENV = os.path.join(BASE_DIR, ".env")
load_dotenv(RUTA_ENV, encoding="utf-8-sig", override=True)

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static")
)

CACHE_DIR = os.path.join(BASE_DIR, "static", "cache")
DECKS_FILE = os.path.join(BASE_DIR, "decks.json")
os.makedirs(CACHE_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "MultiTCGApp/4.0 (compatible; Python requests)",
    "Accept": "application/json"
}

HEADERS_BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01"
}

JUEGOS_VALIDOS = {"yugioh", "digimon", "magic", "vanguard", "fftcg", "fab"}

MEMORIA_FFTCG = []
MEMORIA_FAB = []
MODELOS_GROQ_CACHE = []

TCGCSV_CATEGORIAS = {
    "vanguard": 16,
    "fftcg": 24,
    "fab": 62,
    "digimon": 63
}

PRECIOS_MEMORIA = {}
PRECIOS_SINCRONIZANDO = set()

LOCK_PRECIOS = threading.Lock()
LOCK_DECKS = threading.Lock()
LOCK_DATASETS = threading.Lock()

PALABRAS_SELLADO = (
    "booster", "display", "case", "starter deck", "structure deck",
    "box", "pack", "bundle", "sleeve", "playmat", "deck box", "tin", "gift set"
)

REGLAS_JUEZ_POR_JUEGO = {
    "yugioh": (
        "Sos un Juez Oficial Nivel 3 de Konami para Yu-Gi-Oh! TCG. "
        "Analizá estrictamente el PSCT (Problem-Solving Card Text) en inglés de las cartas involucradas: "
        "distinguí Costo (antes de ';') vs Efecto, condiciones de activación (':'), "
        "efectos 'When... you can' (pueden perder el timing si no son el último evento en ocurrir) vs 'If... you can', "
        "Spell Speed (1, 2, 3), resolución de cadenas (CL1, CL2, SEGOC), restricciones del Damage Step y si selecciona (targets) o no."
    ),
    "digimon": (
        "Sos un Juez Oficial de Bandai para Digimon Card Game. "
        "Aplicá las reglas actuales: el jugador en turno tiene prioridad para resolver sus efectos disparados simultáneos primero, "
        "los efectos [On Play] / [When Digivolving] recién generados toman prioridad (LIFO), verificá el Memory Gauge (el turno pasa solo cuando todos los efectos pendientes terminan de resolver y la memoria está del lado rival) y reglas de Deletion/Battle."
    ),
    "magic": (
        "Sos un Juez Nivel 3 de Magic: The Gathering. "
        "Aplicá las Comprehensive Rules actuales: funcionamiento de la Pila (The Stack - LIFO), pase de Prioridad, "
        "State-Based Actions (SBAs), diferencia entre habilidades activadas, disparadas y de reemplazo, y fases de combate."
    ),
    "vanguard": (
        "Sos un Juez Oficial de Bushiroad para Cardfight!! Vanguard (Standard / OverDress / Divinez). "
        "Aplicá las reglas de resolución de habilidades AUTO en espera, costos (Counter Blast, Soul Blast, Energy Blast), "
        "pasos de batalla (Guard Step, Drive Check, Overtrigger) y Persona Ride."
    ),
    "fftcg": (
        "Sos un Juez Oficial de Final Fantasy TCG (Square Enix). "
        "Aplicá las reglas de la Stack, pago de CP (Crystal Points) descartando cartas o haciendo Dull a Backups, "
        "Field Abilities vs Auto-Abilities vs Action Abilities, EX Bursts y resolución de daño/combate."
    ),
    "fab": (
        "Sos un Juez Oficial de Legend Story Studios para Flesh and Blood TCG. "
        "Aplicá las Comprehensive Rules actuales: Combat Chain (Layer, Attack, Defend, Reaction, Damage, Resolution, Close Step), "
        "Go Again, prioridad en el Reaction Step, Arcane Barrier y equipamiento."
    )
}

REGLAS_ARMADO_POR_JUEGO = {
    "yugioh": "Main Deck de 40 a 60 cartas (ideal 40-42), Extra Deck de hasta 15 cartas y Side Deck de hasta 15 cartas. Máximo 3 copias por carta respetando la Banlist TCG vigente.",
    "digimon": "Main Deck exacto de 50 cartas y Digi-Egg Deck de 0 a 5 cartas. Máximo 4 copias por código de carta, respetando la curva de niveles (Lv.3 a Lv.6/7) y sinergia de colores.",
    "magic": "Main Deck mínimo de 60 cartas y Sideboard de hasta 15 cartas (máximo 4 copias salvo tierras básicas), o 100 cartas singleton si el usuario pide Commander. Respetá curva de maná y base de tierras.",
    "vanguard": "Mazo Standard de 50 cartas exactas (4 Ride Deck + 46 Main Deck, incluyendo 16 Triggers con 1 Overtrigger y hasta 4 Sentinelas) y máximo 4 copias por nombre, respetando Nación/Clan.",
    "fftcg": "Main Deck exacto de 50 cartas, máximo 3 copias por código de carta, equilibrando Forwards, Backups, Summons y elementos para generar CP de forma consistente.",
    "fab": "Formato Classic Constructed (60 a 80 cartas incluyendo Héroe, Armas y Equipo; máximo 3 copias por color/pitch) o Blitz (40 cartas, 2 copias) si el usuario lo indica. Respetá clase/talento del Héroe y balance de Pitch Rojo/Amarillo/Azul."
}


def a_entero(valor):
    try:
        return int(valor)
    except (ValueError, TypeError):
        return 0


def a_flotante(valor):
    try:
        return float(valor)
    except (ValueError, TypeError):
        return 0.0


def escribir_json_atomico(ruta, datos, indent=None):
    """Guarda JSON en un archivo temporal y reemplaza el destino para evitar corrupción."""
    ruta_tmp = f"{ruta}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(ruta_tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=indent)
        os.replace(ruta_tmp, ruta)
    finally:
        if os.path.exists(ruta_tmp):
            try:
                os.remove(ruta_tmp)
            except OSError:
                pass


def normalizar_rareza(juego, rareza_raw):
    if not rareza_raw:
        return "Común", 2

    txt = str(rareza_raw).strip()
    low = txt.lower()

    if juego == "fab":
        mapa_fab = {
            "t": ("Token", 1), "c": ("Common", 2), "r": ("Rare", 3),
            "s": ("Super Rare", 4), "p": ("Promo", 4), "m": ("Majestic", 5),
            "l": ("Legendary", 6), "f": ("Fabled", 7), "v": ("Marvel", 7)
        }
        if low in mapa_fab:
            return mapa_fab[low]

    if juego == "fftcg":
        mapa_ff = {
            "c": ("Common", 2), "s": ("Starter", 3), "r": ("Rare", 4),
            "pr": ("Promo", 4), "h": ("Hero", 5), "l": ("Legend", 6)
        }
        if low in mapa_ff:
            return mapa_ff[low]

    if juego == "digimon":
        mapa_dgm = {
            "c": ("Common", 2), "u": ("Uncommon", 3), "r": ("Rare", 4),
            "p": ("Promo", 4), "sr": ("Super Rare", 5), "sec": ("Secret Rare", 6)
        }
        if low in mapa_dgm:
            return mapa_dgm[low]

    if juego == "vanguard":
        mapa_vg = {
            "c": ("C", 2), "r": ("R", 3), "pr": ("PR", 4), "rr": ("RR", 4),
            "rrr": ("RRR", 5), "vr": ("VR", 6), "gr": ("GR", 6), "or": ("OR", 6),
            "sp": ("SP", 7), "sec": ("SEC", 7), "ffr": ("FFR", 7), "dsr": ("DSR", 7), "lsr": ("LSR", 7)
        }
        if low in mapa_vg:
            return mapa_vg[low]

    if any(k in low for k in ("quarter century", "starlight", "ghost", "fabled", "marvel")):
        return txt.title(), 7
    if any(k in low for k in ("secret", "collector", "ultimate", "mythic", "legendary", "legend")):
        return txt.title(), 6
    if any(k in low for k in ("ultra", "majestic", "hero", "super", "special", "bonus")):
        return txt.title(), 5
    if "promo" in low:
        return txt.title(), 4
    if "rare" in low and "uncommon" not in low:
        return txt.title(), 4 if juego in ("magic", "digimon", "fftcg") else 3
    if "uncommon" in low or "starter" in low:
        return txt.title(), 3
    if "common" in low or "short print" in low:
        return txt.title(), 2
    if "token" in low:
        return txt.title(), 1

    return txt, 2


def normalizar_nombre_carta(texto):
    if not texto:
        return ""
    limpio = re.sub(r"\([^)]*\)", " ", str(texto))
    limpio = re.sub(r"\[[^\]]*\]", " ", limpio)
    limpio = re.sub(r"\s-\s[A-Za-z0-9\-/]+$", "", limpio)
    limpio = re.sub(r"[^a-zA-Z0-9\s]", " ", limpio.lower())
    return re.sub(r"\s+", " ", limpio).strip()


def extraer_campo_wiki(patron, texto):
    m = re.search(patron, texto, re.IGNORECASE)
    if not m:
        return ""
    val = m.group(1).strip()
    val = re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", val)
    val = re.sub(r"\{\{[^}]+\}\}", "", val)
    val = re.sub(r"<[^>]+>", " ", val)
    return val.strip()


# --- MOTOR DE PRECIOS MULTI-TCG (TCGCSV / TCGPLAYER) ---
def _descargar_grupo_tcgcsv(cat_id, group_id):
    por_codigo = {}
    por_nombre = {}
    try:
        r_pr = requests.get(
            f"https://tcgcsv.com/tcgplayer/{cat_id}/{group_id}/prices",
            headers=HEADERS,
            timeout=12
        )
        if r_pr.status_code != 200:
            return por_codigo, por_nombre

        precios_pid = {}
        for item in r_pr.json().get("results", []):
            pid = item.get("productId")
            precio = a_flotante(item.get("marketPrice") or item.get("midPrice") or item.get("lowPrice"))
            if pid and precio > 0:
                if pid not in precios_pid or precio < precios_pid[pid]:
                    precios_pid[pid] = precio

        if not precios_pid:
            return por_codigo, por_nombre

        r_prod = requests.get(
            f"https://tcgcsv.com/tcgplayer/{cat_id}/{group_id}/products",
            headers=HEADERS,
            timeout=12
        )
        if r_prod.status_code != 200:
            return por_codigo, por_nombre

        for prod in r_prod.json().get("results", []):
            pid = prod.get("productId")
            precio = precios_pid.get(pid)
            if not precio:
                continue

            nombre_raw = prod.get("name", "")
            nombre_low = nombre_raw.lower()
            if any(p in nombre_low for p in PALABRAS_SELLADO):
                continue

            codigo = ""
            for ext in prod.get("extendedData", []):
                if ext.get("name", "").lower() in ("number", "card number", "code"):
                    codigo = str(ext.get("value", "")).strip().upper()
                    break

            if not codigo:
                m_cod = re.search(r"\b([A-Z]{1,4}\d{0,2}-\d{2,3}[A-Z]?|\d{1,2}-\d{3}[A-Z])\b", nombre_raw.upper())
                if m_cod:
                    codigo = m_cod.group(1)

            if codigo:
                if codigo not in por_codigo or precio < por_codigo[codigo]:
                    por_codigo[codigo] = round(precio, 2)

            base = normalizar_nombre_carta(nombre_raw)
            if base:
                if base not in por_nombre or precio < por_nombre[base]:
                    por_nombre[base] = round(precio, 2)

                for color in ("red", "yellow", "blue"):
                    if f"({color})" in nombre_low:
                        clave_color = f"{base}|{color}"
                        if clave_color not in por_nombre or precio < por_nombre[clave_color]:
                            por_nombre[clave_color] = round(precio, 2)
    except Exception:
        pass

    return por_codigo, por_nombre


def _sincronizar_precios_worker(juego):
    cat_id = TCGCSV_CATEGORIAS.get(juego)
    if not cat_id:
        return

    print(f"[Precios] Sincronizando cotizaciones USD de '{juego}' desde TCGCSV...")
    por_codigo = {}
    por_nombre = {}

    try:
        r_grp = requests.get(
            f"https://tcgcsv.com/tcgplayer/{cat_id}/groups",
            headers=HEADERS,
            timeout=15
        )
        if r_grp.status_code != 200:
            print(f"[Precios] No se pudieron listar expansiones de '{juego}' (HTTP {r_grp.status_code}).")
            return

        grupos = [g["groupId"] for g in r_grp.json().get("results", []) if "groupId" in g]

        with ThreadPoolExecutor(max_workers=12) as executor:
            futuros = [executor.submit(_descargar_grupo_tcgcsv, cat_id, gid) for gid in grupos]
            for fut in as_completed(futuros):
                cods, noms = fut.result()
                for k, v in cods.items():
                    if k not in por_codigo or v < por_codigo[k]:
                        por_codigo[k] = v
                for k, v in noms.items():
                    if k not in por_nombre or v < por_nombre[k]:
                        por_nombre[k] = v

        datos_finales = {"por_codigo": por_codigo, "por_nombre": por_nombre}
        ruta = os.path.join(CACHE_DIR, f"precios_{juego}.json")
        escribir_json_atomico(ruta, datos_finales)

        with LOCK_PRECIOS:
            PRECIOS_MEMORIA[juego] = datos_finales

        print(f"[Precios] '{juego}' listo: {len(por_nombre)} cartas y {len(por_codigo)} códigos cacheados.")
    except Exception as e:
        print(f"[Precios] Error sincronizando '{juego}': {e}")
    finally:
        with LOCK_PRECIOS:
            PRECIOS_SINCRONIZANDO.discard(juego)


def iniciar_sincronizacion_precios(juego, forzar=False):
    if juego not in TCGCSV_CATEGORIAS:
        return False

    ruta = os.path.join(CACHE_DIR, f"precios_{juego}.json")
    if not forzar and os.path.exists(ruta):
        return False

    with LOCK_PRECIOS:
        if juego in PRECIOS_SINCRONIZANDO:
            return True
        PRECIOS_SINCRONIZANDO.add(juego)

    hilo = threading.Thread(target=_sincronizar_precios_worker, args=(juego,), daemon=True)
    hilo.start()
    return True


def esta_sincronizando_precios(juego):
    with LOCK_PRECIOS:
        return juego in PRECIOS_SINCRONIZANDO


def obtener_precio_tcg(juego, nombre, codigo="", pitch=""):
    if juego not in TCGCSV_CATEGORIAS:
        return 0.0

    with LOCK_PRECIOS:
        datos = PRECIOS_MEMORIA.get(juego)

    if datos is None:
        ruta = os.path.join(CACHE_DIR, f"precios_{juego}.json")
        if os.path.exists(ruta):
            try:
                with open(ruta, "r", encoding="utf-8") as f:
                    datos = json.load(f)
                with LOCK_PRECIOS:
                    PRECIOS_MEMORIA[juego] = datos
            except Exception:
                datos = None

    if not datos:
        iniciar_sincronizacion_precios(juego, forzar=False)
        return 0.0

    por_codigo = datos.get("por_codigo", {})
    por_nombre = datos.get("por_nombre", {})

    if codigo:
        cod_up = str(codigo).strip().upper()
        if cod_up in por_codigo:
            return a_flotante(por_codigo[cod_up])

    base = normalizar_nombre_carta(nombre)
    if juego == "fab" and pitch:
        mapa_pitch = {"1": "red", "2": "yellow", "3": "blue"}
        color = mapa_pitch.get(str(pitch).strip())
        if color and f"{base}|{color}" in por_nombre:
            return a_flotante(por_nombre[f"{base}|{color}"])

    if base in por_nombre:
        return a_flotante(por_nombre[base])

    return 0.0


# --- PERSISTENCIA DE MAZOS (THREAD-SAFE Y ATÓMICA) ---
def cargar_mazos():
    with LOCK_DECKS:
        if not os.path.exists(DECKS_FILE):
            return []
        try:
            with open(DECKS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []


def guardar_mazos_disco(mazos):
    escribir_json_atomico(DECKS_FILE, mazos, indent=2)


def normalizar_mazo_payload(datos):
    juego = str(datos.get("game", "yugioh")).strip().lower()
    if juego not in JUEGOS_VALIDOS:
        juego = "yugioh"

    return {
        "id": str(datos.get("id")).strip() if datos.get("id") else str(uuid.uuid4())[:8],
        "name": str(datos.get("name") or "Mi Mazo").strip()[:80] or "Mi Mazo",
        "game": juego,
        "main": datos.get("main") if isinstance(datos.get("main"), list) else [],
        "secondary": datos.get("secondary") if isinstance(datos.get("secondary"), list) else [],
        "side": datos.get("side") if isinstance(datos.get("side"), list) else [],
        "notes": str(datos.get("notes") or "")[:4000]
    }


def guardar_imagen_cache(card_id, url_remota):
    if not url_remota:
        return ""
    id_limpio = "".join(c for c in str(card_id) if c.isalnum() or c in ("_", "-"))
    nombre_archivo = f"{id_limpio}.jpg"
    ruta_completa = os.path.join(CACHE_DIR, nombre_archivo)

    if not os.path.exists(ruta_completa):
        try:
            r = requests.get(url_remota, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                with open(ruta_completa, "wb") as f:
                    f.write(r.content)
            else:
                return url_remota
        except Exception:
            return url_remota

    return f"/static/cache/{nombre_archivo}"


def cargar_dataset_local(nombre_archivo, urls_remotas, timeout=40):
    with LOCK_DATASETS:
        ruta = os.path.join(CACHE_DIR, nombre_archivo)
        if os.path.exists(ruta):
            try:
                with open(ruta, "r", encoding="utf-8") as f:
                    datos = json.load(f)
                    if datos:
                        return datos
            except Exception:
                pass

        if isinstance(urls_remotas, str):
            urls_remotas = [urls_remotas]

        for url in urls_remotas:
            try:
                r = requests.get(url, headers=HEADERS_BROWSER, timeout=timeout)
                if r.status_code == 200:
                    datos = r.json()
                    escribir_json_atomico(ruta, datos)
                    return datos
            except Exception as e:
                print(f"[TCG] Error descargando {url}: {e}")
        return []


def cargar_base_fftcg():
    global MEMORIA_FFTCG
    with LOCK_DATASETS:
        if MEMORIA_FFTCG:
            return MEMORIA_FFTCG

        ruta_ff = os.path.join(CACHE_DIR, "fftcg_cards_sqex.json")
        if os.path.exists(ruta_ff):
            try:
                with open(ruta_ff, "r", encoding="utf-8") as f:
                    data_ff = json.load(f)
                    MEMORIA_FFTCG = data_ff.get("cards", []) if isinstance(data_ff, dict) else data_ff
                    if MEMORIA_FFTCG:
                        return MEMORIA_FFTCG
            except Exception:
                MEMORIA_FFTCG = []

        payload_sqex = {
            "language": "en", "text": "", "type": [], "element": [],
            "cost": [], "rarity": [], "power": [], "category_1": [],
            "set": [], "multicard": "", "ex_burst": "", "code": "",
            "special": "", "exactmatch": 0
        }
        headers_sqex = {
            **HEADERS_BROWSER,
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://fftcg.square-enix-games.com/en/card-browser"
        }
        try:
            r_ff = requests.post(
                "https://fftcg.square-enix-games.com/en/get-cards",
                json=payload_sqex,
                headers=headers_sqex,
                timeout=30
            )
            if r_ff.status_code == 200:
                data_ff = r_ff.json()
                MEMORIA_FFTCG = data_ff.get("cards", []) if isinstance(data_ff, dict) else data_ff
                if MEMORIA_FFTCG:
                    escribir_json_atomico(ruta_ff, data_ff)
                    return MEMORIA_FFTCG
        except Exception as e_ff:
            print(f"[FFTCG] Error Square Enix: {e_ff}")

        try:
            r_ffd = requests.get("https://ffdecks.com/api/cards/basic", headers=HEADERS_BROWSER, timeout=20)
            if r_ffd.status_code == 200:
                data_ff = r_ffd.json()
                MEMORIA_FFTCG = data_ff.get("cards", []) if isinstance(data_ff, dict) else data_ff
                if MEMORIA_FFTCG:
                    escribir_json_atomico(ruta_ff, data_ff)
        except Exception as e_ffd:
            print(f"[FFTCG] Error FFDecks: {e_ffd}")

        return MEMORIA_FFTCG


def formatear_carta_yugioh(c, usar_cache_img=True):
    raw_id = str(c["id"])
    tipo = c.get("type", "")
    es_extra = any(x in tipo for x in ["Fusion", "Synchro", "XYZ", "Link"])
    if "Monster" in tipo:
        cat = "Monstruo"
    elif "Spell" in tipo:
        cat = "Magia"
    elif "Trap" in tipo:
        cat = "Trampa"
    else:
        cat = "Otro"

    nivel = c.get("level") or c.get("rank") or c.get("linkval") or 0
    precios = c.get("card_prices", [{}])[0]
    precio_usd = a_flotante(
        precios.get("tcgplayer_price")
        or precios.get("cardmarket_price")
        or precios.get("coolstuffinc_price")
        or 0.0
    )
    ban_info = c.get("banlist_info", {}).get("ban_tcg", "Unlimited")

    mejor_rareza = ("Common", 2)
    for st in c.get("card_sets", []):
        r_lbl, r_rk = normalizar_rareza("yugioh", st.get("set_rarity", ""))
        if r_rk > mejor_rareza[1]:
            mejor_rareza = (r_lbl, r_rk)

    id_unico = f"YGO_{raw_id}"
    imagenes = c.get("card_images", [{}])
    img = imagenes[0].get("image_url_small") or imagenes[0].get("image_url", "")

    return {
        "id": id_unico,
        "raw_id": raw_id,
        "name": c.get("name", ""),
        "game": "yugioh",
        "zone": "secondary" if es_extra else "main",
        "category": cat,
        "cost": a_entero(nivel),
        "power": a_entero(c.get("atk")),
        "price": precio_usd,
        "rarity": mejor_rareza[0],
        "rarity_rank": mejor_rareza[1],
        "ban_status": ban_info,
        "type_line": f"{tipo} / {c.get('race', '')} ({c.get('attribute', 'SPELL/TRAP')})",
        "desc": c.get("desc", ""),
        "image": guardar_imagen_cache(id_unico, img) if usar_cache_img else img
    }


def llamar_motor_ia(system_prompt, user_prompt, max_tokens=1000):
    global MODELOS_GROQ_CACHE
    load_dotenv(RUTA_ENV, encoding="utf-8-sig", override=True)

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    error_detalle = ""

    if groq_key:
        try:
            headers_groq = {
                "Authorization": f"Bearer {groq_key}",
                "Content-Type": "application/json"
            }

            if not MODELOS_GROQ_CACHE:
                try:
                    r_mod = requests.get("https://api.groq.com/openai/v1/models", headers=headers_groq, timeout=8)
                    if r_mod.status_code == 200:
                        disponibles = [
                            m["id"] for m in r_mod.json().get("data", [])
                            if not any(x in m["id"].lower() for x in ["whisper", "guard", "tts", "vision", "audio"])
                        ]
                        preferidos = [m for m in disponibles if any(k in m.lower() for k in ["70b", "llama", "deepseek", "qwen"])]
                        MODELOS_GROQ_CACHE = preferidos + [m for m in disponibles if m not in preferidos]
                except Exception as e_mod:
                    print(f"Aviso al listar modelos de Groq: {e_mod}")

            modelos_candidatos = MODELOS_GROQ_CACHE or [
                "llama-3.3-70b-versatile",
                "llama-3.1-8b-instant",
                "llama3-70b-8192",
                "gemma2-9b-it"
            ]

            for modelo_actual in modelos_candidatos[:4]:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers_groq,
                    json={
                        "model": modelo_actual,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.25,
                        "max_tokens": max_tokens
                    },
                    timeout=22
                )
                if r.status_code == 200:
                    texto = r.json()["choices"][0]["message"]["content"]
                    return {"respuesta": texto, "motor": f"Groq ({modelo_actual})"}
                else:
                    error_detalle = f"Modelo {modelo_actual} devolvió HTTP {r.status_code}"
        except Exception as e:
            error_detalle = str(e)

    if gemini_key and gemini_key.startswith("AIza"):
        try:
            url_gem = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            r = requests.post(
                url_gem,
                headers={"Content-Type": "application/json"},
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": 0.25}
                },
                timeout=22
            )
            if r.status_code == 200:
                texto = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return {"respuesta": texto, "motor": "Gemini 2.5 Flash"}
            else:
                error_detalle = f"Gemini devolvió HTTP {r.status_code}"
        except Exception as e:
            error_detalle = str(e)

    return {
        "respuesta": (
            f"⚠️ **No se pudo conectar al motor IA.**\n\n"
            f"- ¿GROQ_API_KEY configurada en .env?: **{'SÍ' if groq_key else 'NO'}**\n"
            f"- Detalle técnico: `{error_detalle or 'Clave no encontrada en .env'}`"
        ),
        "motor": "Diagnóstico"
    }


@app.route("/")
def inicio():
    return render_template("index.html")


@app.route("/manifest.json")
def manifest():
    datos_pwa = {
        "name": "Multi-TCG Deck Studio & Judge",
        "short_name": "Multi-TCG",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f1115",
        "theme_color": "#e63946",
        "icons": [
            {
                "src": "https://cdn-icons-png.flaticon.com/512/3813/3813681.png",
                "sizes": "512x512",
                "type": "image/png"
            }
        ]
    }
    return Response(json.dumps(datos_pwa), mimetype="application/json")


@app.route("/api/precios/sincronizar/<juego>", methods=["POST", "GET"])
def api_sincronizar_precios(juego):
    if juego not in JUEGOS_VALIDOS:
        return jsonify({"ok": False, "mensaje": "TCG no válido."}), 400
    if juego not in TCGCSV_CATEGORIAS:
        return jsonify({"ok": True, "mensaje": f"{juego.upper()} ya trae precios en vivo desde su API oficial."})
    iniciar_sincronizacion_precios(juego, forzar=True)
    return jsonify({"ok": True, "estado": "sincronizando", "juego": juego})


@app.route("/api/decks", methods=["GET"])
def obtener_decks():
    return jsonify(cargar_mazos())


@app.route("/api/decks", methods=["POST"])
def guardar_deck():
    datos_raw = request.get_json(silent=True)
    if not isinstance(datos_raw, dict):
        return jsonify({"error": "Payload inválido"}), 400

    mazo_limpio = normalizar_mazo_payload(datos_raw)

    with LOCK_DECKS:
        if os.path.exists(DECKS_FILE):
            try:
                with open(DECKS_FILE, "r", encoding="utf-8") as f:
                    mazos = json.load(f)
                    if not isinstance(mazos, list):
                        mazos = []
            except Exception:
                mazos = []
        else:
            mazos = []

        for i, m in enumerate(mazos):
            if m.get("id") == mazo_limpio["id"]:
                mazos[i] = mazo_limpio
                break
        else:
            mazos.append(mazo_limpio)

        guardar_mazos_disco(mazos)

    return jsonify(mazo_limpio)


@app.route("/api/decks/<deck_id>", methods=["DELETE"])
def eliminar_deck(deck_id):
    with LOCK_DECKS:
        if os.path.exists(DECKS_FILE):
            try:
                with open(DECKS_FILE, "r", encoding="utf-8") as f:
                    mazos = json.load(f)
                    if not isinstance(mazos, list):
                        mazos = []
            except Exception:
                mazos = []
        else:
            mazos = []

        mazos = [m for m in mazos if m.get("id") != deck_id]
        guardar_mazos_disco(mazos)

    return jsonify({"ok": True})


@app.route("/api/juez", methods=["POST"])
def consultar_juez():
    datos = request.get_json(silent=True) or {}
    juego = datos.get("juego", "yugioh")
    if juego not in JUEGOS_VALIDOS:
        juego = "yugioh"
    modo = datos.get("modo", "ruling")
    pregunta = str(datos.get("pregunta", "")).strip()
    contexto_cartas = str(datos.get("contexto_cartas", ""))[:6000]

    if not pregunta:
        return jsonify({"respuesta": "Escribí tu consulta o las cartas base para que pueda ayudarte."}), 400

    if modo == "deckbuilder":
        regla_armado = REGLAS_ARMADO_POR_JUEGO.get(juego, REGLAS_ARMADO_POR_JUEGO["yugioh"])
        system_prompt = (
            f"Sos un Arquitecto Competitivo de Mazos (Deckbuilder Top Tier) especializado en {juego.upper()}.\n"
            f"REGLAS DE CONSTRUCCIÓN DEL JUEGO: {regla_armado}\n\n"
            "INSTRUCCIONES OBLIGATORIAS:\n"
            "1. Respetá OBLIGATORIAMENTE todas las cartas que mencione el jugador en su pedido: nunca las saques ni las reemplaces; armá la estrategia, motores y ratios alrededor de ellas.\n"
            "2. Respondé en español claro, pero escribí TODOS los nombres de cartas exactamente en inglés para que el jugador pueda buscarlas directo en el Armador.\n"
            "3. Usá exactamente esta estructura:\n"
            "   - **🎯 Estrategia Central:** Cómo ganás aprovechando las cartas que pidió el jugador.\n"
            "   - **📋 Lista Competitiva Sugerida:** Separada por zonas (Main Deck, Extra/Secundario y Side Deck) con cantidades exactas (`3x Card Name`) sumando un total legal.\n"
            "   - **⚡ Combos Clave y Sinergias:** Pasos concretos para explotar las cartas elegidas.\n"
            "   - **🔧 Ajustes Budget / Techs:** Alternativas económicas o cartas para adaptar al meta local.\n"
        )
        if contexto_cartas:
            system_prompt += f"\nCARTAS QUE EL JUGADOR YA TIENE CARGADAS EN SU MAZO ACTUAL:\n{contexto_cartas}\n"
        return jsonify(llamar_motor_ia(system_prompt, pregunta, max_tokens=1600))

    regla_base = REGLAS_JUEZ_POR_JUEGO.get(juego, REGLAS_JUEZ_POR_JUEGO["yugioh"])
    system_prompt = (
        f"{regla_base}\n\n"
        "INSTRUCCIONES DE FORMATO:\n"
        "1. Respondé SIEMPRE en español claro, pero mantené los nombres de cartas y términos técnicos clave en inglés.\n"
        "2. Empezá siempre con un '**Veredicto Rápido:**' (Sí se puede / No se puede / Cómo resuelve en 1 o 2 oraciones) para no demorar el duelo.\n"
        "3. Luego agregá '**Explicación de Reglas (Ruling):**' explicando paso a paso por qué ocurre así según el texto de las cartas y las mecánicas del juego.\n"
    )
    if contexto_cartas:
        system_prompt += f"\nTEXTO OFICIAL DE CARTAS EN EL MAZO/BÚSQUEDA ACTUAL DEL JUGADOR:\n{contexto_cartas}\n"

    return jsonify(llamar_motor_ia(system_prompt, pregunta, max_tokens=900))


@app.route("/api/analizar_mazo", methods=["POST"])
def analizar_mazo():
    datos = request.get_json(silent=True) or {}
    juego = datos.get("juego", "yugioh")
    if juego not in JUEGOS_VALIDOS:
        juego = "yugioh"
    nombre_mazo = str(datos.get("nombre", "Mi Mazo")).strip()
    lista_mazo = str(datos.get("lista_mazo", "")).strip()

    if not lista_mazo:
        return jsonify({"respuesta": "Agregá cartas a tu mazo primero para que el Coach IA pueda analizarlo."}), 400

    system_prompt = (
        f"Sos un Coach Competitivo Top Tier de {juego.upper()}. "
        "Analizá la lista de cartas del jugador y respondé en español manteniendo los nombres de cartas en inglés con esta estructura exacta:\n"
        "1. **🎯 Plan de Juego y Condición de Victoria:** Cómo gana este mazo.\n"
        "2. **⚡ Combos y Sinergias Clave:** Qué cartas buscar primero y cómo conectan entre sí.\n"
        "3. **🛡️ Puntos Débiles y Choke Points:** Qué interrupciones del rival frenan a este mazo y cómo jugar alrededor de ellas.\n"
        "4. **🔧 Recomendaciones de Optimización y Side Deck:** Qué ratios ajustar o qué cartas agregar para hacerlo más consistente."
    )
    user_prompt = f"Analizá este mazo llamado '{nombre_mazo}' ({juego}):\n\n{lista_mazo}"

    return jsonify(llamar_motor_ia(system_prompt, user_prompt, max_tokens=1100))


@app.route("/api/importar_ydk", methods=["POST"])
def importar_ydk():
    datos = request.get_json(silent=True) or {}
    contenido = str(datos.get("contenido", ""))
    if not contenido.strip():
        return jsonify({"error": "Archivo vacío"}), 400

    main_ids = []
    extra_ids = []
    side_ids = []
    seccion = None

    for linea in contenido.splitlines():
        linea = linea.strip()
        if not linea:
            continue
        if linea.startswith("#main"):
            seccion = "main"
        elif linea.startswith("#extra"):
            seccion = "extra"
        elif linea.startswith("!side"):
            seccion = "side"
        elif not linea.startswith("#"):
            limpio = linea.lstrip("0")
            if limpio.isdigit():
                if seccion == "main":
                    main_ids.append(limpio)
                elif seccion == "extra":
                    extra_ids.append(limpio)
                elif seccion == "side":
                    side_ids.append(limpio)

    todos_unicos = list(set(main_ids + extra_ids + side_ids))
    if not todos_unicos:
        return jsonify({"main": [], "secondary": [], "side": []})

    ids_param = ",".join(todos_unicos)
    url = f"https://db.ygoprodeck.com/api/v7/cardinfo.php?id={ids_param}"
    mapa_cartas = {}

    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for c in r.json().get("data", []):
                carta_obj = formatear_carta_yugioh(c, usar_cache_img=True)
                mapa_cartas[str(c["id"])] = carta_obj
                for img_item in c.get("card_images", []):
                    if "id" in img_item:
                        mapa_cartas[str(img_item["id"])] = carta_obj
    except Exception as e:
        print(f"Error importando YDK: {e}")

    main_armado = [mapa_cartas[i] for i in main_ids if i in mapa_cartas]
    extra_armado = [mapa_cartas[i] for i in extra_ids if i in mapa_cartas]
    side_armado = [mapa_cartas[i] for i in side_ids if i in mapa_cartas]

    return jsonify({"main": main_armado, "secondary": extra_armado, "side": side_armado})


def _parsear_paginas_vanguard(pages, filtro_clan="", filtro_grado="", filtro_tipo=""):
    cartas_vg = []
    for page_id, p in pages.items():
        revs = p.get("revisions", [])
        if not revs:
            continue
        wikitext = revs[0].get("slots", {}).get("main", {}).get("*", "") or revs[0].get("*", "")
        if "CardTable" not in wikitext and "| grade" not in wikitext.lower():
            continue

        img = p.get("thumbnail", {}).get("source") or p.get("original", {}).get("source") or ""
        if not img:
            continue

        grado_num = a_entero(extraer_campo_wiki(r"\|\s*grade\s*=\s*(\d+)", wikitext))
        if filtro_grado and str(grado_num) != filtro_grado:
            continue

        clan = extraer_campo_wiki(r"\|\s*clan\s*=\s*([^\n|]+)", wikitext)
        nacion = extraer_campo_wiki(r"\|\s*nation\s*=\s*([^\n|]+)", wikitext)
        if filtro_clan:
            fl = filtro_clan.lower()
            if fl not in clan.lower() and fl not in nacion.lower() and fl not in wikitext.lower():
                continue

        if filtro_tipo and filtro_tipo.lower() not in wikitext.lower():
            continue

        poder_num = a_entero(extraer_campo_wiki(r"\|\s*power\s*=\s*(\d+)", wikitext))
        etiqueta_faccion = " / ".join([x for x in (nacion, clan) if x])

        rareza_raw = extraer_campo_wiki(r"\|\s*rarity\s*=\s*([^\n|]+)", wikitext)
        if not rareza_raw:
            m_rar = re.search(r"\b(DSR|LSR|FFR|SEC|SP|VR|GR|OR|RRR|RR|PR|R|C)\b", wikitext)
            rareza_raw = m_rar.group(1) if m_rar else "C"
        r_lbl, r_rk = normalizar_rareza("vanguard", rareza_raw.split(",")[0].strip())

        efecto = ""
        m_ef = re.search(r"\|\s*effect\s*=\s*(.*?)(?=\n\|\s*[a-zA-Z_]+\s*=|\n\}\})", wikitext, re.IGNORECASE | re.DOTALL)
        if m_ef:
            efecto = m_ef.group(1).strip()
            efecto = re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", efecto)
            efecto = re.sub(r"\{\{[^}|]+\|([^}]+)\}\}", r"[\1]", efecto)
            efecto = re.sub(r"\{\{([^}]+)\}\}", r"[\1]", efecto)
            efecto = re.sub(r"'''?", "", efecto)
            efecto = re.sub(r"<br\s*/?>", "\n", efecto, flags=re.IGNORECASE)
            efecto = re.sub(r"<[^>]+>", "", efecto).strip()

        titulo = p.get("title", "")
        cartas_vg.append({
            "id": f"CFV_{page_id}",
            "raw_id": str(page_id),
            "name": titulo,
            "game": "vanguard",
            "zone": "secondary" if grado_num >= 4 else "main",
            "category": f"Grado {grado_num}",
            "cost": grado_num,
            "power": poder_num,
            "price": obtener_precio_tcg("vanguard", titulo),
            "rarity": r_lbl,
            "rarity_rank": r_rk,
            "ban_status": "Unlimited",
            "type_line": f"Grade {grado_num}" + (f" / {etiqueta_faccion}" if etiqueta_faccion else ""),
            "desc": efecto or "No effect text.",
            "image": img
        })
    return cartas_vg


# --- ENDPOINT DE BÚSQUEDA MULTI-TCG CON FILTROS AVANZADOS ---
@app.route("/api/buscar")
def buscar():
    juego = request.args.get("juego", "yugioh").strip().lower()
    if juego not in JUEGOS_VALIDOS:
        return jsonify([])

    nombre = request.args.get("q", "").strip()
    f1 = request.args.get("f1", "").strip()
    f2 = request.args.get("f2", "").strip()
    f3 = request.args.get("f3", "").strip()
    f4 = request.args.get("f4", "").strip()

    if not any([nombre, f1, f2, f3, f4]):
        return jsonify([])

    cartas = []

    try:
        # 1. YU-GI-OH! (f1=Atributo, f2=Raza/Tipo, f3=Nivel/Rango, f4=Arquetipo)
        if juego == "yugioh":
            params = {}
            if nombre:
                params["fname"] = nombre
            if f1:
                params["attribute"] = f1
            if f2:
                params["race"] = f2
            if f3:
                params["level"] = f3
            if f4:
                params["archetype"] = f4

            r = requests.get("https://db.ygoprodeck.com/api/v7/cardinfo.php", params=params, headers=HEADERS, timeout=12)

            if r.status_code != 200 and f4:
                params.pop("archetype", None)
                params["fname"] = f"{nombre} {f4}".strip()
                r = requests.get("https://db.ygoprodeck.com/api/v7/cardinfo.php", params=params, headers=HEADERS, timeout=12)

            if r.status_code == 200:
                for c in r.json().get("data", [])[:40]:
                    cartas.append(formatear_carta_yugioh(c, usar_cache_img=False))

        # 2. DIGIMON TCG (f1=Color, f2=Tipo, f3=Nivel, f4=Digi-Type o Efecto)
        elif juego == "digimon":
            params = {"series": "Digimon Card Game"}
            if nombre:
                params["n"] = nombre
            if f1:
                params["color"] = f1
            if f2:
                params["type"] = f2
            elif f3 and not (nombre or f1 or f4):
                params["type"] = "Digimon"
            if f4:
                params["digitype"] = f4

            r = requests.get("https://digimoncard.io/api-public/search.php", params=params, headers=HEADERS, timeout=14)
            data = r.json() if r.status_code == 200 else []

            if (not isinstance(data, list) or not data) and f4:
                params.pop("digitype", None)
                params["desc"] = f4
                r = requests.get("https://digimoncard.io/api-public/search.php", params=params, headers=HEADERS, timeout=14)
                data = r.json() if r.status_code == 200 else []

            if isinstance(data, list):
                if f3:
                    data = [c for c in data if str(c.get("level") or "") == f3]
                for idx, c in enumerate(data[:40]):
                    codigo = c.get("cardnumber") or c.get("id") or f"unk_{idx}"
                    img = c.get("image_url") or f"https://images.digimoncard.io/images/cards/{codigo}.jpg"
                    tipo = c.get("type", "Digimon")
                    nom = c.get("name", "Digimon")
                    r_lbl, r_rk = normalizar_rareza("digimon", c.get("cardrarity") or c.get("rarity") or "Common")
                    cartas.append({
                        "id": f"DGM_{codigo}",
                        "raw_id": str(codigo),
                        "name": nom,
                        "game": "digimon",
                        "zone": "secondary" if tipo == "Digi-Egg" else "main",
                        "category": tipo,
                        "cost": a_entero(c.get("level") or c.get("play_cost")),
                        "power": a_entero(c.get("dp")),
                        "price": obtener_precio_tcg("digimon", nom, codigo),
                        "rarity": r_lbl,
                        "rarity_rank": r_rk,
                        "ban_status": "Unlimited",
                        "type_line": f"{tipo} / {c.get('color', '')} (Lv.{c.get('level', '-')})",
                        "desc": c.get("maineffect") or c.get("soureeffect") or "No effect",
                        "image": img
                    })

        # 3. MAGIC: THE GATHERING (f1=Color, f2=Tipo, f3=CMC, f4=Tribu/Keyword)
        elif juego == "magic":
            partes = []
            if nombre:
                partes.append(nombre)
            if f1:
                partes.append(f"c:{f1.lower()}")
            if f2:
                partes.append(f"t:{f2.lower()}")
            if f3:
                partes.append("mv>=6" if f3 == "6+" else f"mv={f3}")
            if f4:
                partes.append(f'(t:"{f4}" OR o:"{f4}")')

            r = requests.get(
                "https://api.scryfall.com/cards/search",
                params={"q": " ".join(partes)},
                headers=HEADERS,
                timeout=12
            )
            if r.status_code == 200:
                for c in r.json().get("data", [])[:40]:
                    img = c.get("image_uris", {}).get("normal", "")
                    if not img and "card_faces" in c:
                        img = c["card_faces"][0].get("image_uris", {}).get("normal", "")
                    if not img:
                        continue

                    t_line = c.get("type_line", "")
                    if "Creature" in t_line:
                        cat = "Criatura"
                    elif "Land" in t_line:
                        cat = "Tierra"
                    elif "Instant" in t_line or "Sorcery" in t_line:
                        cat = "Hechizo"
                    else:
                        cat = "Otro"

                    pr_obj = c.get("prices", {})
                    precio_raw = (
                        pr_obj.get("usd")
                        or pr_obj.get("usd_foil")
                        or pr_obj.get("usd_etched")
                        or pr_obj.get("eur")
                        or 0.0
                    )
                    r_lbl, r_rk = normalizar_rareza("magic", c.get("rarity", "common"))

                    cartas.append({
                        "id": f"MTG_{c['id']}",
                        "raw_id": str(c.get("collector_number", "")),
                        "name": c.get("name", ""),
                        "game": "magic",
                        "zone": "main",
                        "category": cat,
                        "cost": a_entero(c.get("cmc")),
                        "power": a_entero(c.get("power")),
                        "price": a_flotante(precio_raw),
                        "rarity": r_lbl,
                        "rarity_rank": r_rk,
                        "ban_status": "Unlimited",
                        "type_line": t_line,
                        "desc": c.get("oracle_text") or (c["card_faces"][0].get("oracle_text", "") if "card_faces" in c else ""),
                        "image": img
                    })

        # 4. CARDFIGHT!! VANGUARD (f1=Nación/Clan, f2=Grado, f3=Tipo, f4=Arquetipo/Raza)
        elif juego == "vanguard":
            base_params = {
                "action": "query",
                "format": "json",
                "prop": "pageimages|revisions",
                "piprop": "thumbnail|original",
                "pithumbsize": 300,
                "rvprop": "content",
                "rvslots": "main"
            }

            if f1 and not any([nombre, f2, f3, f4]):
                params_cat = {
                    **base_params,
                    "generator": "categorymembers",
                    "gcmtitle": f"Category:{f1}",
                    "gcmnamespace": 0,
                    "gcmtype": "page",
                    "gcmlimit": 50
                }
                r_wiki = requests.get("https://cardfight.fandom.com/api.php", params=params_cat, headers=HEADERS_BROWSER, timeout=15)
                if r_wiki.status_code == 200:
                    pages = r_wiki.json().get("query", {}).get("pages", {})
                    cartas = _parsear_paginas_vanguard(pages, filtro_clan="", filtro_grado=f2, filtro_tipo=f3)[:40]
            else:
                partes_vg = []
                if nombre:
                    partes_vg.append(nombre)
                if f4:
                    partes_vg.append(f4)
                if f1:
                    partes_vg.append(f'incategory:"{f1}"')
                if f2:
                    partes_vg.append(f'"Grade {f2}"')
                if f3:
                    partes_vg.append(f'"{f3}"')

                params_sr = {
                    **base_params,
                    "generator": "search",
                    "gsrsearch": " ".join(partes_vg),
                    "gsrlimit": 45,
                    "gsrnamespace": 0
                }
                r_wiki = requests.get("https://cardfight.fandom.com/api.php", params=params_sr, headers=HEADERS_BROWSER, timeout=15)
                if r_wiki.status_code == 200:
                    pages = r_wiki.json().get("query", {}).get("pages", {})
                    cartas = _parsear_paginas_vanguard(pages, filtro_clan=f1, filtro_grado=f2, filtro_tipo=f3)[:40]

                if not cartas and f1:
                    texto_fb = " ".join([x for x in (nombre, f4, f1, f"Grade {f2}" if f2 else "", f3) if x])
                    params_sr["gsrsearch"] = texto_fb
                    r_wiki = requests.get("https://cardfight.fandom.com/api.php", params=params_sr, headers=HEADERS_BROWSER, timeout=15)
                    if r_wiki.status_code == 200:
                        pages = r_wiki.json().get("query", {}).get("pages", {})
                        cartas = _parsear_paginas_vanguard(pages, filtro_clan=f1, filtro_grado=f2, filtro_tipo=f3)[:40]

        # 5. FINAL FANTASY TCG (f1=Elemento, f2=Tipo, f3=Costo, f4=Juego FF / Job)
        elif juego == "fftcg":
            base_ff = cargar_base_fftcg()
            termino_low = nombre.lower()
            f1_low, f2_low, f4_low = f1.lower(), f2.lower(), f4.lower()

            for c in base_ff:
                nombre_carta = c.get("name_en") or c.get("name") or ""
                if termino_low and termino_low not in nombre_carta.lower():
                    continue

                elementos = c.get("element") or c.get("elements") or []
                if isinstance(elementos, str):
                    elementos = [elementos]
                if f1_low and not any(f1_low in str(el).lower() for el in elementos):
                    continue

                tipo_ff = c.get("type_en") or c.get("type") or "Forward"
                if f2_low and f2_low not in tipo_ff.lower():
                    continue

                costo_ff = a_entero(c.get("cost"))
                if f3:
                    if f3 == "6+" and costo_ff < 6:
                        continue
                    elif f3 != "6+" and str(costo_ff) != f3:
                        continue

                texto_ef = c.get("text_en") or c.get("abilities") or ""
                cat_juego = f"{c.get('category_1', '')} {c.get('category_2', '')} {c.get('category', '')} {c.get('job_en', '')} {c.get('job', '')}"
                if f4_low and f4_low not in cat_juego.lower() and f4_low not in texto_ef.lower():
                    continue

                codigo = c.get("code") or c.get("serial_number") or "FF"
                imgs = c.get("images", {})
                img = ""
                if isinstance(imgs, dict):
                    full_list = imgs.get("full") or imgs.get("thumbs") or []
                    img = full_list[0] if isinstance(full_list, list) and full_list else (full_list if isinstance(full_list, str) else "")
                elif isinstance(c.get("image"), str):
                    img = c.get("image")

                texto_limpio = re.sub(r"\[\[br\]\]", "\n", texto_ef, flags=re.IGNORECASE)
                texto_limpio = re.sub(r"\[\[/?[^\]]+\]\]", "", texto_limpio).strip()

                rareza_ff = c.get("rarity") or (codigo[-1] if codigo and codigo[-1].isalpha() else "C")
                r_lbl, r_rk = normalizar_rareza("fftcg", rareza_ff)
                cat_vis = c.get("category_1") or c.get("category") or ""

                cartas.append({
                    "id": f"FF_{codigo}",
                    "raw_id": str(codigo),
                    "name": f"{nombre_carta} ({codigo})",
                    "game": "fftcg",
                    "zone": "main",
                    "category": tipo_ff,
                    "cost": costo_ff,
                    "power": a_entero(c.get("power")),
                    "price": obtener_precio_tcg("fftcg", nombre_carta, codigo),
                    "rarity": r_lbl,
                    "rarity_rank": r_rk,
                    "ban_status": "Unlimited",
                    "type_line": f"{tipo_ff} / {', '.join(elementos)}" + (f" ({cat_vis})" if cat_vis else ""),
                    "desc": texto_limpio,
                    "image": img
                })
                if len(cartas) >= 40:
                    break

        # 6. FLESH AND BLOOD (f1=Clase/Talento, f2=Tipo, f3=Pitch, f4=Keyword/Texto)
        elif juego == "fab":
            global MEMORIA_FAB
            if not MEMORIA_FAB:
                MEMORIA_FAB = cargar_dataset_local(
                    "fab_cards.json",
                    [
                        "https://raw.githubusercontent.com/the-fab-cube/flesh-and-blood-cards/develop/json/english/card.json",
                        "https://raw.githubusercontent.com/the-fab-cube/flesh-and-blood-cards/main/json/english/card.json"
                    ],
                    timeout=45
                )

            termino_low = nombre.lower()
            f1_low, f2_low, f4_low = f1.lower(), f2.lower(), f4.lower()

            for c in MEMORIA_FAB:
                nom_base = c.get("name", "")
                if termino_low and termino_low not in nom_base.lower():
                    continue

                tipos = c.get("types", [])
                tipos_low = [t.lower() for t in tipos]
                if f1_low and f1_low not in tipos_low:
                    continue
                if f2_low and f2_low not in tipos_low:
                    continue

                pitch = str(c.get("pitch") or "")
                if f3 and pitch != f3:
                    continue

                texto_fab = c.get("functional_text_plain", "")
                kws = " ".join(c.get("card_keywords", []) or [])
                if f4_low and f4_low not in texto_fab.lower() and f4_low not in kws.lower():
                    continue

                printings = c.get("printings", [])
                img = next((p.get("image_url") for p in printings if p.get("image_url")), "")
                if not img:
                    continue

                codigo = c.get("unique_id", "FAB")
                es_sec = any(t in tipos for t in ["Hero", "Weapon", "Equipment"])

                mejor_rareza = ("Common", 2)
                for p in printings:
                    r_lbl, r_rk = normalizar_rareza("fab", p.get("rarity", "C"))
                    if r_rk > mejor_rareza[1]:
                        mejor_rareza = (r_lbl, r_rk)

                cartas.append({
                    "id": f"FAB_{codigo}",
                    "raw_id": str(codigo),
                    "name": f"{nom_base}" + (f" (Pitch {pitch})" if pitch else ""),
                    "game": "fab",
                    "zone": "secondary" if es_sec else "main",
                    "category": tipos[0] if tipos else "Action",
                    "cost": a_entero(c.get("cost")),
                    "power": a_entero(c.get("power")),
                    "price": obtener_precio_tcg("fab", nom_base, codigo, pitch),
                    "rarity": mejor_rareza[0],
                    "rarity_rank": mejor_rareza[1],
                    "ban_status": "Unlimited",
                    "type_line": ", ".join(tipos),
                    "desc": texto_fab,
                    "image": img
                })
                if len(cartas) >= 40:
                    break

    except Exception as e:
        print(f"Error en búsqueda de {juego}: {e}")

    resp = make_response(jsonify(cartas))
    if juego in TCGCSV_CATEGORIAS and esta_sincronizando_precios(juego):
        resp.headers["X-Precios-Sincronizando"] = "true"
    return resp


if __name__ == "__main__":
    debug_activo = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    puerto = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=puerto, debug=debug_activo)