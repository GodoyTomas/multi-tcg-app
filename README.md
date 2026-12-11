# 🃏 Multi-TCG Deck Studio & AI Judge

Aplicación web full-stack desarrollada con **Python (Flask)** y **JavaScript** para construir, analizar, cotizar y testear mazos competitivos en **6 Trading Card Games**, integrando un **Juez Oficial / Arquitecto de Mazos con IA** y una **Mesa de Duelo en Vivo** instalable como PWA en celular.

---

## ✨ Funcionalidades Principales

### 🛠️ Armador de Mazos Multi-TCG
* **Filtros dinámicos nativos por juego:** Cambian automáticamente según el TCG elegido y permiten buscar incluso sin escribir el nombre de la carta (por ejemplo, filtrar por **Nación/Clan** en Vanguard, **Atributo/Raza/Arquetipo** en Yu-Gi-Oh!, **Color/Tipo/CMC** en Magic, **Elemento/CP** en FFTCG o **Clase/Pitch** en Flesh and Blood).
* **Precios reales en USD y Rarezas:** Muestra cotizaciones de mercado y etiquetas de rareza en los 6 juegos, con ordenamiento por precio (mayor/menor), rareza, nivel/costo, ATK/poder o nombre.
* **Validación de reglas y Banlist:** Control automático de copias máximas, límites de Main/Extra/Side Deck y restricciones oficiales de Banlist (`Forbidden`, `Limited`, `Semi-Limited`).
* **Sideboarding rápido (`⇄`):** Mueve copias entre Main/Extra Deck y Side Deck con un solo clic.
* **Notas persistentes:** Espacio dedicado en cada mazo para documentar combos, plan de sideboard y cartas pendientes.
* **Importación y Exportación:** Soporte nativo para archivos `.ydk` de Yu-Gi-Oh! (Main, Extra y Side) y exportación en texto al portapapeles para el resto de los juegos.
* **Gestión de mazos:** Buscador por nombre, filtro por TCG, clonado de listas (`📋 Clonar`), presupuesto USD en vivo y protección contra pérdida de cambios sin guardar.

### 📊 Métricas, Probabilidades y Coach IA
* **Análisis visual:** KPIs de legalidad del mazo, presupuesto total estimado en USD, curva de nivel/costo y distribución por categoría.
* **Calculadora Hipergeométrica (Anti-Brick):** Cálculo exacto de probabilidad de robar *starters*, *handtraps* o cartas clave en mano inicial.
* **Simulador de Mano Inicial:** Prueba manos de 5 cartas, manos de 6 (Turno 2) y robo incremental (`+1 Robar`).
* **Coach Competitivo IA (Deck Doctor):** Analiza sinergias, condición de victoria, *choke points* y sugiere ajustes de ratios y Side Deck.

### ⚖️ Juez Oficial & Arquitecto de Mazos IA
* **Modo Juez (Rulings):** Responde dudas de reglas en tiempo real aplicando la normativa específica de cada juego (PSCT y cadenas en Yu-Gi-Oh!, Stack en Magic, Memory Gauge en Digimon, Combat Chain en FaB, etc.) usando el contexto de las cartas cargadas.
* **Modo Arquitecto (Deckbuilder):** Genera estrategias y listas competitivas legales alrededor de las cartas base que indique el jugador, respetándolas obligatoriamente.
* **Motor IA dual con fallback:** Descubrimiento dinámico de modelos en **Groq** con respaldo automático en **Google Gemini 2.5 Flash**.

### ⚔️ Mesa de Duelo en Vivo
* **Contador de Vida (LP) con Historial:** Presets rápidos (8000, 20, 40, 0), división a la mitad (`÷ 2`), registro de cambios y botón **Deshacer (`↩️`)**.
* **Marcador Best of 3 (Bo3) y Turnos:** Control de victorias de match y contador de turno actual.
* **Digimon Memory Gauge:** Barra interactiva de memoria de `-10` a `+10`.
* **Herramientas de torneo:** Cronómetro oficial de ronda (45/50 min), dados D6/D20 y lanzamiento de moneda.
* **Persistencia local:** Guarda el estado del duelo automáticamente en `localStorage` para evitar reinicios accidentales al recargar la página.

---

## 🎮 TCGs Soportados y Fuentes de Datos

| TCG | API de Cartas | Fuente de Precios USD | Estrategia de Caché |
| :--- | :--- | :--- | :--- |
| **Yu-Gi-Oh!** | YGOPRODeck API v7 | YGOPRODeck (TCGplayer / Cardmarket) | En vivo + caché local de imágenes `.ydk` |
| **Magic: The Gathering** | Scryfall API | Scryfall (`usd`, `usd_foil`, `usd_etched`, `eur`) | En vivo |
| **Digimon TCG** | DigimonCard.io API | TCGCSV / TCGplayer (Cat. `63`) | Sincronización paralela en disco |
| **Cardfight!! Vanguard** | Cardfight Wiki (MediaWiki API) | TCGCSV / TCGplayer (Cat. `16`) | Sincronización paralela en disco |
| **Final Fantasy TCG** | Square Enix API + respaldo FFDecks | TCGCSV / TCGplayer (Cat. `24`) | Base completa + precios en disco |
| **Flesh and Blood** | The Fab Cube (GitHub JSON) | TCGCSV / TCGplayer (Cat. `62`) | Base completa + precios en disco |

---

## 🏗️ Arquitectura y Decisiones Técnicas

* **Backend concurrente y seguro:** Escrito en Python/Flask con escritura atómica de archivos JSON (`os.replace`) y bloqueos por hilos (`threading.Lock`) para evitar corrupción de `decks.json` y cachés locales.
* **Descarga paralela de cotizaciones:** Uso de `ThreadPoolExecutor` en segundo plano para sincronizar precios de **TCGCSV** sin bloquear las búsquedas del usuario, notificando el estado mediante el header HTTP `X-Precios-Sincronizando`.
* **Seguridad Frontend:** Escape estricto de HTML en respuestas de IA, nombres de mazos y tarjetas para prevenir inyección XSS, además de *fallbacks* SVG para imágenes externas caídas.
* **PWA Ready:** Incluye `/manifest.json` para instalar y usar la Mesa de Duelo o el Armador como aplicación desde el celular en red local.

```text
.
├── app.py                  # Servidor Flask, integraciones API, caché TCGCSV y motor IA
├── templates/
│   └── index.html          # SPA responsiva (Mis Mazos, Armador, Métricas, Juez IA, Duelo)
├── static/
│   └── cache/              # Caché local de bases JSON, precios USD e imágenes .ydk
├── decks.json              # Persistencia local de mazos guardados
├── requirements.txt        # Dependencias de Python
├── .env                    # Claves de API (excluido de Git)
└── .gitignore
```

---

## 🚀 Instalación y Uso Local

### 1. Clonar el repositorio
```bash
git clone <url-del-repositorio>
cd <carpeta-del-proyecto>
```

### 2. Crear entorno virtual e instalar dependencias
```bash
python -m venv venv

# En Windows (PowerShell):
.\venv\Scripts\Activate.ps1

# En Linux / macOS:
source venv/bin/activate

pip install -r requirements.txt
```

### 3. Configurar variables de entorno
Creá un archivo `.env` en la raíz del proyecto con al menos una clave de IA:

```env
GROQ_API_KEY=tu_clave_de_groq_aqui
GEMINI_API_KEY=tu_clave_de_gemini_opcional
FLASK_DEBUG=true
PORT=5000
```

### 4. Ejecutar la aplicación
```bash
python app.py
```

Abrí `http://127.0.0.1:5000` en tu navegador (o la IP local de tu PC en el puerto `5000` para abrirlo desde el celular).

---

## ⌨️ Atajos de Teclado

* **`Ctrl + S`:** Guarda el mazo activo desde el Armador.
* **`Esc`:** Cierra el modal de detalle de carta.
* **`Enter`:** Ejecuta búsquedas, crea mazos o envía consultas al Juez IA.

---

## 📄 Licencia

© 2026 — Todos los derechos reservados.