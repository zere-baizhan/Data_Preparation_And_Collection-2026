"""
Builds report/project_report.docx from the ACTUAL pipeline outputs
(data/*.json, data/*.csv, figures/*.png, report/*_log.txt) and the ACTUAL
source code (code excerpts are read with `inspect`), so the report always
matches the repository. The title-page layout is taken from the author's
previous KBTU lab report (report/template.docx).

Run after `python main.py`:   python report/build_report.py
"""
import inspect
import json
import sqlite3
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
import pandas as pd
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import analysis, api_client, cleaner, config, consumer, loader, producer, validator  # noqa: E402

DATA, FIG, REPORT = ROOT / "data", ROOT / "figures", ROOT / "report"
TEMPLATE = REPORT / "template.docx"
OUT = REPORT / "project_report.docx"
SUBMISSION_DATE = "27.11.2026"

stats = json.loads((DATA / "pipeline_stats.json").read_text())
summary = json.loads((DATA / "analysis_summary.json").read_text())
run_log = (REPORT / "pipeline_run_log.txt").read_text()
err_log = (REPORT / "error_handling_log.txt").read_text()


# =============================================================== helpers
def setup_styles(doc):
    styles = doc.styles
    if "Heading 2" not in [s.name for s in styles]:
        h2 = styles.add_style("Heading 2", WD_STYLE_TYPE.PARAGRAPH)
        h2.base_style = styles["Normal"]
        h2.font.name, h2.font.size, h2.font.bold = "Times New Roman", Pt(12), True
        h2.font.color.rgb = RGBColor(0x11, 0x11, 0x11)
        h2.paragraph_format.space_before, h2.paragraph_format.space_after = Pt(10), Pt(4)
        h2.paragraph_format.keep_with_next = True
    code = styles.add_style("Code", WD_STYLE_TYPE.PARAGRAPH)
    code.base_style = styles["Normal"]
    code.font.name, code.font.size = "Courier New", Pt(8)
    code.element.rPr.rFonts.set(qn("w:eastAsia"), "Courier New")
    code.paragraph_format.space_before = code.paragraph_format.space_after = Pt(0)
    code.paragraph_format.line_spacing = 1.0
    cap = styles.add_style("Caption SIS", WD_STYLE_TYPE.PARAGRAPH)
    cap.base_style = styles["Normal"]
    cap.font.size, cap.font.italic = Pt(9.5), True
    cap.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(8)
    styles["Normal"].font.size = Pt(11)


def h1(doc, text):
    doc.add_paragraph(text, style="Heading 1")


def h2(doc, text):
    doc.add_paragraph(text, style="Heading 2")


def para(doc, text, bold_prefix=None):
    p = doc.add_paragraph()
    if bold_prefix:
        p.add_run(bold_prefix).bold = True
    p.add_run(text)
    p.paragraph_format.space_after = Pt(6)
    return p


def bullets(doc, items):
    for item in items:
        p = doc.add_paragraph(style="List Paragraph")
        if isinstance(item, tuple):
            p.add_run("• " + item[0]).bold = True
            p.add_run(item[1])
        else:
            p.add_run("• " + item)
        p.paragraph_format.space_after = Pt(2)


def shade(cell, hex_fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): hex_fill})
    tc_pr.append(shd)


def code_block(doc, text, caption=None):
    table = doc.add_table(rows=1, cols=1)
    table.style = "TableGrid"
    cell = table.rows[0].cells[0]
    shade(cell, "F4F4F2")
    cell.paragraphs[0].style = "Code"
    lines = text.rstrip("\n").split("\n")
    cell.paragraphs[0].add_run(lines[0])
    for line in lines[1:]:
        cell.add_paragraph(line, style="Code")
    if caption:
        doc.add_paragraph(caption, style="Caption SIS")
    else:
        doc.add_paragraph().paragraph_format.space_after = Pt(2)


TABLE_COUNT = [0]
FIGURE_COUNT = [0]
LISTING_COUNT = [0]


def table(doc, header, rows, title, widths=None, font=9):
    TABLE_COUNT[0] += 1
    cap = doc.add_paragraph(f"Table {TABLE_COUNT[0]}. {title}", style="Caption SIS")
    cap.paragraph_format.keep_with_next = True
    cap.paragraph_format.space_after = Pt(2)
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "TableGrid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(str(h))
        r.bold, r.font.size = True, Pt(font)
        shade(c, "E4E3DF")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            cells[i].paragraphs[0].add_run(str(v)).font.size = Pt(font)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def figure(doc, path, title, width=16.5):
    FIGURE_COUNT[0] += 1
    doc.add_picture(str(path), width=Cm(width))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.paragraphs[-1].paragraph_format.keep_with_next = True
    doc.add_paragraph(f"Figure {FIGURE_COUNT[0]}. {title}", style="Caption SIS")


def next_listing(title):
    LISTING_COUNT[0] += 1
    return f"Listing {LISTING_COUNT[0]}. {title}"


def listing(doc, obj, title, start=None, end=None, max_lines=60):
    """Insert real source code of a function/object (optionally a slice of lines)."""
    LISTING_COUNT[0] += 1
    src = inspect.getsource(obj)
    lines = src.split("\n")
    if start is not None:
        s = next(i for i, l in enumerate(lines) if start in l)
        e = next((i for i, l in enumerate(lines[s + 1:], s + 1) if end and end in l), len(lines) - 1) if end else len(lines) - 1
        lines = lines[s:e + 1]
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ["    ..."]
    file = Path(inspect.getsourcefile(obj)).relative_to(ROOT)
    code_block(doc, "\n".join(lines), f"Listing {LISTING_COUNT[0]}. {title} ({file})")


def log_section(text, start_marker, end_marker=None, max_lines=40):
    lines = text.split("\n")
    s = next(i for i, l in enumerate(lines) if start_marker in l)
    e = next((i for i, l in enumerate(lines[s + 1:], s + 1) if end_marker and end_marker in l), len(lines)) if end_marker else len(lines)
    out = lines[s:e]
    return "\n".join(out[:max_lines])


def page_break(doc):
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def draw_architecture(path):
    fig, ax = plt.subplots(figsize=(12, 6.2))
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 6.4)
    ax.axis("off")
    blue, orange, aqua, gray = "#2a78d6", "#eb6834", "#1baf7a", "#52514e"
    boxes = {
        "api": (0.2, 4.6, "USGS Earthquake API\nGeoJSON over HTTPS", gray),
        "client": (2.7, 4.6, "api_client.py\npaging, retries,\nerror handling", blue),
        "raw": (2.7, 2.9, "raw_api_response.json\nraw_data.csv\n(original data)", gray),
        "prod": (5.2, 4.6, "producer.py\nKafkaProducer\nJSON serializer", blue),
        "topic": (7.7, 4.6, "Kafka broker (KRaft)\ntopic usgs_earthquakes\n3 partitions", orange),
        "cons": (10.0, 4.6, "consumer.py\nKafkaConsumer group\nEND_OF_STREAM stop", blue),
        "val": (10.0, 2.6, "validator.py\nPandera schema\nR1-R7 + 4 TEST rows", aqua),
        "inv": (10.0, 0.6, "invalid_records.csv\n(quarantine)", gray),
        "clean": (7.7, 2.6, "cleaner.py\npandas + NumPy\nfilter / groupby / pivot", aqua),
        "load": (5.2, 2.6, "loader.py\nSQLite UPSERT\nPRIMARY KEY", aqua),
        "db": (5.2, 0.6, "data/output.db\nearthquakes, load_runs", orange),
        "eda": (2.7, 0.6, "analysis.py (EDA, figures)\nverify.py (counts, checks)", blue),
    }
    w, h = 1.8, 1.15
    centers = {}
    for key, (x, y, label, color) in boxes.items():
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.03,rounding_size=0.08",
                                    linewidth=1.6, edgecolor=color, facecolor="white"))
        ax.text(x + w / 2, y + h / 2, label, ha="center", va="center", fontsize=8.6, color="#0b0b0b")
        centers[key] = (x + w / 2, y + h / 2)

    def arrow(a, b, label=None, side=(0, 0)):
        (x1, y1), (x2, y2) = centers[a], centers[b]
        if abs(y1 - y2) < .1:
            x1, x2 = (x1 + w / 2, x2 - w / 2) if x2 > x1 else (x1 - w / 2, x2 + w / 2)
        else:
            y1, y2 = (y1 - h / 2, y2 + h / 2) if y2 < y1 else (y1 + h / 2, y2 - h / 2)
        ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=12,
                                     linewidth=1.3, color="#52514e"))
        if label:
            ax.text((x1 + x2) / 2 + side[0], (y1 + y2) / 2 + side[1], label, fontsize=7.5,
                    color="#52514e", ha="center")

    arrow("api", "client", "HTTP GET", (0, .12))
    arrow("client", "raw", "save", (.3, 0))
    arrow("client", "prod", "records", (0, .12))
    arrow("prod", "topic", "JSON bytes", (0, .12))
    arrow("topic", "cons", "poll", (0, .12))
    arrow("cons", "val", "dicts", (.3, 0))
    arrow("val", "inv", "invalid", (.35, 0))
    arrow("val", "clean", "valid", (0, .12))
    arrow("clean", "load", "processed", (0, .12))
    arrow("load", "db", "", (0, 0))
    arrow("db", "eda", "SQL", (0, .12))
    ax.text(6, 6.15, "SIS2 pipeline architecture (orchestrated by main.py)", ha="center",
            fontsize=12, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


# =============================================================== build
def build():
    doc = Document(str(TEMPLATE))
    setup_styles(doc)
    body = doc.element.body
    paragraphs = doc.paragraphs

    # ---------------- title page (from the template)
    def set_text(p, text, bold=None):
        for r in p.runs[1:]:
            r._element.getparent().remove(r._element)
        if p.runs:
            p.runs[0].text = text
            if bold is not None:
                p.runs[0].bold = bold
        else:
            p.add_run(text).bold = bold
    set_text(paragraphs[10], "SIS 2 – Project Report")
    set_text(paragraphs[11], "Data Streaming and Validation Pipeline with Apache Kafka and Pandera")
    set_text(paragraphs[12], "Project: USGS Earthquake Catalog → Kafka → Pandera → pandas/NumPy → SQLite3 → EDA")
    paragraphs[12].alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_text(paragraphs[14], "Group members: Baizhan Zere (individual project)", True)
    set_text(paragraphs[15], " ID: 23B031238", True)
    set_text(paragraphs[16], "Group number: individual (1 member)", True)
    set_text(paragraphs[17], "Course: Data Collection & Preparation", True)
    set_text(paragraphs[32], SUBMISSION_DATE, True)
    last_title = paragraphs[33]._element
    # remove everything after the title page (keep final section properties)
    remove = False
    for el in list(body):
        if remove and el.tag != qn("w:sectPr"):
            body.remove(el)
        if el is last_title:
            remove = True
    page_break(doc)

    c, p, v, cl, ld = stats["collect"], stats["produce"], stats["consume"], stats["validate"], stats["clean"]
    load_runs = stats["load"]["runs"]
    desc, fig1, fig2, fig3, fig4 = (summary["descriptive"], summary["fig1_magnitude"], summary["fig2_depth"],
                                    summary["fig3_daily"], summary["fig4_regions"])
    raw = pd.read_csv(DATA / "raw_data.csv")
    proc = pd.read_csv(DATA / "processed_earthquakes.csv")

    # ---------------- contents
    h1(doc, "Contents")
    for line in ["1. Introduction", "2. Data Source and Collection", "3. Pipeline Architecture",
                 "4. Apache Kafka Implementation", "5. Pandera Validation", "6. Data Cleaning and Transformation",
                 "7. SQLite3 Database Implementation", "8. Exploratory Data Analysis",
                 "9. Pipeline Testing and Verification", "10. Conclusions", "11. Individual Contributions",
                 "12. References", "Appendix A. Execution procedure"]:
        doc.add_paragraph(line).paragraph_format.space_after = Pt(1)
    page_break(doc)

    # ================================================================ 1
    h1(doc, "1. Introduction")
    h2(doc, "1.1 Project background")
    para(doc, "Earthquakes are recorded continuously by seismic networks around the world. The United States "
              "Geological Survey (USGS) merges the reports of these networks into one public catalogue, the "
              "ANSS Comprehensive Catalog (ComCat), and serves it through a REST API. Every event comes with "
              "numerical measurements (magnitude, depth, coordinates, station statistics), categorical "
              "attributes (magnitude type, reporting network, review status, alert level) and timestamps, "
              "which makes it a good source for a data-engineering pipeline.")
    h2(doc, "1.2 Problem description")
    para(doc, "Raw API data cannot be analysed directly: it arrives as nested GeoJSON with epoch-millisecond "
              "timestamps, it contains non-earthquake events (explosions, landslides), many fields are empty, "
              "place names are free text, and records can be revised after publication. In real systems such "
              "data also has to be moved between services reliably. The problem is to build a reproducible "
              "pipeline that moves the data through a message broker, rejects invalid records with clear "
              "reasons, prepares the rest for analysis, stores it without duplicates and answers analytical "
              "questions about global seismicity.")
    h2(doc, "1.3 Project objectives")
    bullets(doc, [
        "Collect at least 200 real earthquake records from the USGS API with Python, with error handling.",
        "Stream every record through a real Apache Kafka broker (producer → topic → consumer) as JSON.",
        "Validate the received records with a Pandera schema of at least five rules and quarantine invalid rows.",
        "Clean and transform the data with pandas and NumPy (missing values, duplicates, types, text, "
        "NumPy features, filtering, GroupBy, pivot_table/melt).",
        "Store the result in SQLite3 with a primary key and show that repeated loading is idempotent.",
        "Perform EDA with at least three visualisations and verify record counts across all stages.",
    ])
    h2(doc, "1.4 Expected outcomes")
    para(doc, "A single command (python main.py) that runs all stages, a SQLite database containing only valid, "
              "cleaned earthquakes, quarantined invalid records with error messages, five figures, a record-count "
              "report proving that no data was lost or duplicated, and answers to four research questions: "
              "(Q1) how magnitudes are distributed and whether they follow the Gutenberg–Richter law, (Q2) how "
              "magnitude relates to depth, (Q3) when activity peaked in October 2026 and why, and (Q4) which "
              "regions were the most active.")

    # ================================================================ 2
    h1(doc, "2. Data Source and Collection")
    h2(doc, "2.1 API description and endpoint")
    para(doc, "The USGS FDSN Event Web Service is a free public API that requires no key or registration. "
              "The query endpoint returns a GeoJSON FeatureCollection in which every Feature is one seismic event.")
    table(doc, ["Item", "Value"], [
        ["Endpoint", config.API_URL],
        ["Count endpoint", config.API_URL.replace("/query", "/count")],
        ["Format", "GeoJSON (JSON)"],
        ["Authentication", "none (public)"],
        ["Documentation", "https://earthquake.usgs.gov/fdsnws/event/1/"],
    ], "USGS API overview", widths=[4, 12.5])
    h2(doc, "2.2 Request parameters")
    table(doc, ["Parameter", "Value used", "Meaning"], [
        ["format", "geojson", "response format"],
        ["starttime", config.API_START_TIME, "start of the time window (UTC, inclusive)"],
        ["endtime", config.API_END_TIME, "end of the time window (UTC, exclusive)"],
        ["minmagnitude", config.API_MIN_MAGNITUDE, "only events with M ≥ 2.5"],
        ["orderby", "time-asc", "oldest first, stable paging"],
        ["limit", config.API_PAGE_SIZE, "records per request (page size)"],
        ["offset", "1, 501, 1001, …", "1-based position of the first record of the page"],
    ], "Request parameters", widths=[3, 3.5, 10])
    para(doc, "A fixed, closed window (the whole of October 2026) was chosen so that the run is reproducible. "
              "All parameters live in src/config.py and can be changed with environment variables "
              "(see .env.example) without editing the code.")
    h2(doc, "2.3 Data collection procedure")
    bullets(doc, [
        ("Count first: ", "the /count endpoint reports how many events match (2625)."),
        ("Paging: ", "the /query endpoint is called with limit=500 and an increasing offset until a page "
                     "contains fewer than 500 events (6 requests: 5×500 + 125)."),
        ("Error handling: ", "timeouts, connection errors, invalid JSON and HTTP 429/5xx are retried up to 3 times "
                             "with exponential back-off (2 s, 4 s, 8 s); other HTTP errors (e.g. 400 bad parameter) "
                             "stop immediately with a clear message; a response without a 'features' list is rejected; "
                             "fewer than 200 records raises APICollectionError."),
        ("Raw data preservation: ", "the unchanged GeoJSON features are saved to data/raw_api_response.json and a "
                                    "flattened copy with identical values to data/raw_data.csv before any cleaning."),
    ])
    listing(doc, api_client._get_with_retries, "HTTP request with retries and error handling")
    para(doc, "Collection output from the final run:")
    code_block(doc, log_section(run_log, "[api] USGS query", "STAGE 2a", 12).rstrip("=\n "))
    h2(doc, "2.4 Dataset size and structure")
    para(doc, f"The API returned {c['records']} events; after flattening, the raw table has {raw.shape[0]} rows and "
              f"{raw.shape[1]} columns. Table 4 groups the fields by type (full definitions are in docs/data_dictionary.md).")
    table(doc, ["Kind", "Fields"], [
        ["Numerical", "mag, depth, latitude, longitude, sig, nst, dmin, rms, gap, felt, cdi, mmi"],
        ["Categorical", "magType (8 values), net (11 networks), status, type, alert, tsunami (0/1)"],
        ["Date/time", "time (origin time, epoch ms UTC), updated (last revision, epoch ms UTC)"],
        ["Identifier / text", "id (unique event id), place (free-text location), url"],
    ], "Field types in the raw dataset", widths=[3.2, 13.3])
    h2(doc, "2.5 Examples of collected records")
    ex = raw[["id", "mag", "magType", "place", "time", "depth", "net", "status", "type"]].head(4)
    table(doc, list(ex.columns), ex.values.tolist(), "First four raw records (selected columns, values unchanged)", font=8)

    # ================================================================ 3
    h1(doc, "3. Pipeline Architecture")
    arch = ROOT / "docs" / "pipeline_architecture.png"
    draw_architecture(arch)
    figure(doc, arch, "Complete pipeline architecture and data flow")
    h2(doc, "3.1 Components")
    table(doc, ["Module", "Input", "Output", "Responsibility"], [
        ["src/api_client.py", "USGS API", "raw_api_response.json, raw_data.csv", "collect, page, retry, preserve raw data"],
        ["src/producer.py", "raw records", "Kafka topic", "create topic, serialize JSON, publish, END markers"],
        ["src/consumer.py", "Kafka topic", "consumed_messages.jsonl", "deserialize, stop condition, commit offsets"],
        ["src/validator.py", "consumed records", "validated_records.csv, invalid_records.csv", "Pandera schema, test records, quarantine"],
        ["src/cleaner.py", "validated records", "processed_earthquakes.csv, summary_*.csv", "cleaning, NumPy, filter, GroupBy, reshape"],
        ["src/loader.py", "processed records", "data/output.db", "schema, UPSERT, idempotency, SQL checks"],
        ["src/analysis.py", "SQLite table", "figures/*.png, analysis_summary.json", "EDA statistics and plots"],
        ["src/verify.py", "pipeline_stats.json, DB", "console report", "record counts and consistency checks"],
        ["main.py", "—", "—", "runs stages in order, broker check, timing"],
        ["src/config.py, stats.py", "env variables", "pipeline_stats.json", "settings, per-stage counts"],
    ], "Pipeline components", widths=[3.2, 3.2, 4.8, 5.3], font=8)
    h2(doc, "3.2 Data flow and interaction")
    para(doc, "Each stage reads only the output of the previous stage, so all stages work on connected data: the "
              "producer reads the preserved raw file, the validator reads exactly what the consumer received, the "
              "cleaner reads only Pandera-valid rows, the loader reads the cleaner's output and the analysis reads "
              "the final database. Every stage also writes its record counts to data/pipeline_stats.json, which "
              "verify.py uses to compare the stages. The producer and the consumer never call each other directly: "
              "they are decoupled by the Kafka topic, and the consumer learns that the finite stream has ended from "
              "END_OF_STREAM control messages. main.py runs the stages in order, checks that the broker is reachable "
              "first and prints the duration of every stage.")
    code_block(doc, log_section(run_log, "[main] stage durations", None, 12), "Stage durations of the final run")

    # ================================================================ 4
    h1(doc, "4. Apache Kafka Implementation")
    h2(doc, "4.1 Kafka broker configuration")
    para(doc, "A real Apache Kafka 4.4.0 broker was installed with Homebrew and runs locally in KRaft mode (Kafka's "
              "built-in Raft controller; ZooKeeper is no longer needed). One process acts as both broker and "
              "controller. Key lines of /opt/homebrew/etc/kafka/server.properties:")
    code_block(doc, "process.roles=broker,controller\nnode.id=1\ncontroller.quorum.bootstrap.servers=localhost:9093\n"
                    "listeners=PLAINTEXT://:9092,CONTROLLER://:9093\nadvertised.listeners=PLAINTEXT://localhost:9092\n"
                    "log.dirs=/opt/homebrew/var/lib/kraft-combined-logs\noffsets.topic.replication.factor=1\n"
                    "log.retention.hours=168",
               "Broker configuration (server.properties)")
    para(doc, "The storage directory was formatted once (kafka-storage format --standalone) and the broker was started "
              "with kafka-server-start. The README also documents a binary-download option and a docker-compose.yml.")
    h2(doc, "4.2 Topic configuration")
    table(doc, ["Setting", "Value", "Reason"], [
        ["name", config.KAFKA_TOPIC, "one topic for raw earthquake events"],
        ["partitions", config.KAFKA_PARTITIONS, "parallelism; key = event id keeps one event on one partition"],
        ["replication factor", config.KAFKA_REPLICATION, "single local broker"],
        ["retention.ms", "604800000 (7 days)", "messages can be re-read during the week"],
        ["consumer group", config.KAFKA_CONSUMER_GROUP, "offsets are stored per group"],
    ], "Topic configuration", widths=[3.5, 4.5, 8.5])
    para(doc, "The producer creates the topic with KafkaAdminClient if it does not exist. kafka-topics "
              "--describe confirms the configuration:")
    code_block(doc, log_section(err_log, "Topic: usgs_earthquakes\tTopicId", "$ kafka-consumer-groups", 4).replace("\t", "  "))
    h2(doc, "4.3 Producer implementation")
    listing(doc, producer.ensure_topic, "Topic creation")
    listing(doc, producer.build_producer, "Producer configuration")
    para(doc, "acks='all' makes the broker confirm that each message is stored; retries=5 re-sends after transient "
              "failures. Every record is sent with its USGS id as the key. The producer waits for the "
              "acknowledgement (future.get) of every message and counts successes per partition, then sends one "
              "END_OF_STREAM control message to each partition.")
    listing(doc, producer.publish, "Publishing records and END_OF_STREAM markers", start="    print(f\"[producer] run",
            end="    producer.close()")
    h2(doc, "4.4 Consumer implementation")
    para(doc, "The consumer joins the group sis2-earthquake-consumer, starts from the earliest offset on its first run, "
              "and commits offsets manually after the data is written to disk, so the next run continues where this one "
              "stopped. Termination condition: the loop ends when an END_OF_STREAM marker has been received from every "
              "partition; as a safety net, consumer_timeout_ms stops it after 15 s without messages.")
    listing(doc, consumer.consume, "Consumer loop and termination condition", start="    with open(tmp_path",
            end="            consumer.close()")
    h2(doc, "4.5 JSON serialization and deserialization")
    para(doc, "Kafka stores bytes. The producer converts each Python dict to a JSON string and encodes it in UTF-8; "
              "the consumer decodes UTF-8 and parses the JSON back into a dict. A message that cannot be decoded is "
              "counted as malformed and skipped instead of crashing the consumer.")
    listing(doc, producer.serialize, "JSON serializer")
    listing(doc, consumer.deserialize, "JSON deserializer")
    para(doc, "Example of a stored message read back with kafka-console-consumer (key, then JSON value, shortened):")
    msg = log_section(err_log, "$ kafka-console-consumer", None, 3).split("\n")[1]
    code_block(doc, msg[:330] + " …}")
    h2(doc, "4.6 Message transmission results")
    table(doc, ["Metric", "Value"], [
        ["Records read from raw file", p["attempted"]],
        ["Messages published (acknowledged)", p["published"]],
        ["Failed publishes", p["failed"]],
        ["Per partition (0 / 1 / 2)", " / ".join(str(p["per_partition"][k]) for k in sorted(p["per_partition"]))],
        ["Messages consumed", v["consumed"]],
        ["Malformed messages", v["malformed"]],
        ["Stop reason", v["stop_reason"]],
    ], "Kafka transmission results", widths=[7, 9.5])
    code_block(doc, log_section(run_log, "[producer] created topic", "STAGE 3", 25).rstrip("=\n "),
               "Producer and consumer output of the final run")
    h2(doc, "4.7 Error handling")
    table(doc, ["Situation", "Handling"], [
        ["Broker not running / wrong address", "main.py checks the socket first and exits with code 1; standalone "
                                               "scripts catch KafkaConnectionError/KafkaTimeoutError and print a clear message"],
        ["Single message cannot be queued", "caught (KafkaError, TypeError, ValueError), counted as failed"],
        ["Broker does not acknowledge", "future.get(timeout=30) raises KafkaError → counted as failed; acks='all' + retries=5"],
        ["Malformed JSON / bad UTF-8", "deserialize returns None → message skipped and counted"],
        ["Producer dies before END markers", "consumer idle timeout (15 s) ends the loop"],
        ["Kafka error during consumption", "caught, reported; offsets committed in finally block"],
        ["Consumer run with no new messages", "previous output file is kept (temporary file is discarded)"],
    ], "Kafka error handling", widths=[5.5, 11])
    code_block(doc, log_section(err_log, "$ KAFKA_BOOTSTRAP", "$ kafka-topics", 14),
               "Error-handling demonstration (report/error_handling_log.txt)")
    h2(doc, "4.8 Evidence of successful publishing and consumption")
    para(doc, "kafka-consumer-groups shows that the committed offset of the group equals the log-end offset on every "
              "partition (lag 0). Each partition holds its data messages plus one END_OF_STREAM marker "
              f"({p['per_partition']['0']}+1, {p['per_partition']['1']}+1, {p['per_partition']['2']}+1), i.e. every "
              "published message was consumed.")
    code_block(doc, log_section(err_log, "GROUP ", "$ kafka-console-consumer", 5).strip())

    # ================================================================ 5
    h1(doc, "5. Pandera Validation")
    h2(doc, "5.1 Validation schema")
    para(doc, "Validation runs on the records received from Kafka before any cleaning. A minimal preparation step "
              "only converts types so that Pandera can check them: numeric fields with pd.to_numeric(errors='coerce') "
              "(a value that is not a number becomes NaN and then fails the not-null rule) and epoch-ms timestamps to "
              "UTC datetimes. The schema below is a pandera DataFrameSchema with column checks and one "
              "row-level check.")
    code_block(doc, inspect.getsource(validator).split("# ----------------------------------------------------------------- schema")[1]
               .split("# ----------------------------------------------------------------- helpers")[0].strip(),
               next_listing("Pandera schema (src/validator.py)"))
    h2(doc, "5.2 Validation rules")
    table(doc, ["Rule", "Type", "Columns", "Condition"], [
        ["R1", "required field, format", "id", "not null, ≥ 4 characters, only [A-Za-z0-9_]"],
        ["R2", "numerical range, required", "mag", "not null, 2.5 ≤ mag ≤ 10 (API minimum to physical maximum)"],
        ["R3", "allowed categorical values", "magType, status, alert, tsunami",
         "magType in 17 known USGS types; status ∈ {reviewed, automatic}; alert ∈ {green, yellow, orange, red} or null; tsunami ∈ {0, 1}"],
        ["R4", "domain rule", "type", "event type must be 'earthquake' (explosions, landslides are not part of the study)"],
        ["R5", "numerical boundaries", "latitude, longitude, depth, sig, gap, rms",
         "lat ∈ [−90, 90], lon ∈ [−180, 180], depth ∈ [−10, 800] km, sig ≥ 0, gap ∈ [0, 360], rms ≥ 0"],
        ["R6", "date/time validation", "event_time, updated_time", "valid UTC datetime, inside the requested window [2026-10-01, 2026-11-01)"],
        ["R7", "custom cross-field", "updated_time, event_time", "updated_time ≥ event_time (a record cannot be revised before the event)"],
        ["dtype", "data type validation", "all schema columns", "float / str / datetime64[UTC] enforced by the schema"],
    ], "Validation rules", widths=[1.2, 3.3, 4, 8], font=8)
    h2(doc, "5.3 Validation implementation and handling strategy")
    para(doc, "The schema is applied with lazy=True, so Pandera collects all failures instead of stopping at the "
              "first one. The SchemaErrors.failure_cases table gives, for each failure, the row index, the column, "
              "the check and the failing value; these are grouped per row into a readable error list. The handling "
              "strategy is quarantine: invalid rows are removed from the main flow and written with their errors to "
              "data/invalid_records.csv for review; they are never silently corrected or loaded. Valid rows go to "
              "data/validated_records.csv.")
    listing(doc, validator.validate, "Applying the schema and splitting valid / invalid rows")
    h2(doc, "5.4 Validation testing with deliberately invalid records")
    para(doc, "The real dataset happened to contain two invalid records, but four deliberately invalid TEST records "
              "were still added so that every rule group is demonstrated. They are copies of a real record with "
              "broken values, are marked with _is_test_record=True and ids starting with TEST_ (one has an empty id), "
              "and are always excluded from the final dataset.")
    listing(doc, validator.make_test_records, "Deliberately invalid test records")
    h2(doc, "5.5 Examples of valid and invalid records")
    inv = pd.read_csv(DATA / "invalid_records.csv").fillna("")
    rows = [[("TEST" if r["_is_test_record"] else "REAL"), r["id"] or "(empty)", r["validation_errors"]] for _, r in inv.iterrows()]
    table(doc, ["Kind", "id", "Detected errors"], rows, "All invalid records and their validation errors",
          widths=[1.3, 2.7, 12.5], font=7.5)
    val = pd.read_csv(DATA / "validated_records.csv")
    vx = val[["id", "mag", "magType", "type", "status", "depth", "latitude", "event_time"]].head(3)
    table(doc, list(vx.columns), vx.values.tolist(), "Examples of valid records", font=7.5)
    h2(doc, "5.6 Summary of validation results")
    table(doc, ["Metric", "Count"], [
        ["Records received from Kafka", cl["received"]],
        ["TEST records injected", cl["test_records_injected"]],
        ["Records checked", cl["checked"]],
        ["Valid records (passed to cleaning)", cl["valid"]],
        ["Invalid records – total", cl["invalid_total"]],
        ["  of which real records", f"{cl['invalid_real']} ({', '.join(cl['real_invalid_ids'])})"],
        ["  of which TEST records (detected / injected)", f"{cl['invalid_test']} / {cl['test_records_injected']}"],
        ["Rows violating each rule", ", ".join(f"{k}: {n}" for k, n in sorted(cl["violations_by_rule"].items()))],
    ], "Validation summary", widths=[8, 8.5])
    para(doc, "Interpretation: both real invalid records broke R4 – one landslide (us6000u1j7) and one explosion "
              "(uw714132811) – which the USGS catalogue reports alongside earthquakes but which would bias an "
              "earthquake analysis. All four TEST records were detected, each with the expected rules.")

    # ================================================================ 6
    h1(doc, "6. Data Cleaning and Transformation")
    para(doc, f"Input: {ld['input_rows']} Pandera-valid rows. Output: {ld['output_rows']} rows × {proc.shape[1]} columns "
              "in data/processed_earthquakes.csv.")
    h2(doc, "6.1 Missing-value analysis")
    raw_missing = raw.isna().sum()
    table(doc, ["Column", "Missing (raw, 2625 rows)", "Strategy", "Reason"], [
        ["felt", int(raw_missing["felt"]), "fill 0", "null means nobody submitted a 'Did You Feel It?' report"],
        ["alert", int(raw_missing["alert"]), "fill 'none'", "null means PAGER issued no alert"],
        ["cdi", int(raw_missing["cdi"]), "drop column", f"{raw_missing['cdi'] / len(raw):.0%} missing, not used"],
        ["mmi", int(raw_missing["mmi"]), "drop column", f"{raw_missing['mmi'] / len(raw):.0%} missing, not used"],
        ["gap, dmin", f"{int(raw_missing['gap'])}, {int(raw_missing['dmin'])}", "median of same network",
         "quality metrics depend on the network's station layout"],
        ["place", int(raw_missing["place"]), "'Unknown location'", "keep the event; location is in lat/lon"],
    ], "Missing values and handling", widths=[2.2, 3, 3.4, 7.9], font=8)
    para(doc, f"Missing values in the validated data before cleaning: {ld['missing_before']}; after cleaning: "
              f"{ld['missing_after'] or 'none'}. (The gap/dmin gaps belonged to the landslide record that was quarantined.)")
    h2(doc, "6.2 Duplicate detection and removal")
    para(doc, f"Two levels were checked. (1) Same event id: sort by updated_time and keep the latest revision – "
              f"{ld['duplicate_ids']} duplicates found. (2) Same physical event reported under two ids (same second, "
              f"same location rounded to 0.01°) – {ld['duplicate_physical_events']} found. The USGS catalogue already "
              "merges reports from different networks, so no duplicates existed in this run; the step is still "
              "required because Kafka guarantees at-least-once delivery and an API can repeat records across pages.")
    listing(doc, cleaner.clean, "Missing values and duplicate handling", start="    # 2. missing values",
            end="    log[\"rows_after_dedup\"]")
    h2(doc, "6.3 Data type conversion")
    table(doc, ["Column", "Before", "After"], [
        ["time / updated", "int64 epoch ms", "datetime64[ns, UTC] (event_time, updated_time)"],
        ["sig, nst, felt", "float64 (because of NaN)", "int64 (significance, station_count, felt_reports)"],
        ["tsunami", "float64 0/1", "bool"],
        ["mag_type, network, status, alert, region, …", "object", "category"],
        ["column names", "API names (mag, sig, nst …)", "descriptive snake_case (magnitude, significance, station_count …)"],
    ], "Data type conversions", widths=[5, 4.5, 7])
    h2(doc, "6.4 Text normalisation")
    para(doc, "Categorical codes were stripped and lower-cased. The free-text place field was normalised into a "
              "region: the part after the last comma is taken, distance prefixes ('52 km W of') and directional phrases "
              "('south of the') are removed, ' region' suffixes are dropped, US state codes are expanded and a few "
              f"aliases are merged. This reduced thousands of unique place strings to {ld['distinct_regions']} regions.")
    samples = ["52 km W of Petrolia, CA", "south of the Fiji Islands", "Japan region",
               "South Sandwich Islands region", "central Mid-Atlantic Ridge", "272 km W of Adak, Alaska"]
    table(doc, ["Original place", "Normalised region"], [[s, cleaner.normalise_region(s)] for s in samples],
          "Text normalisation examples (output of normalise_region)", widths=[8, 8.5])
    h2(doc, "6.5 NumPy operations")
    table(doc, ["New column", "NumPy operation", "Purpose"], [
        ["energy_joules, log10_energy", "np.power(10, 1.5·M + 4.8), np.log10", "radiated energy (Gutenberg–Richter energy relation)"],
        ["depth_class", "np.select (<70, <300, else)", "shallow / intermediate / deep"],
        ["mag_class", "np.select (<4, <5, <6, <7, else)", "minor / light / moderate / strong / major"],
        ["distance_from_almaty_km", "np.radians, np.sin, np.cos, np.arcsin, np.sqrt", "vectorised haversine distance"],
        ["magnitude_zscore", "(M − np.mean) / np.std", "standardised magnitude"],
        ["hemisphere", "np.where(lat ≥ 0)", "north / south"],
    ], "NumPy feature engineering", widths=[4.2, 6.3, 6], font=8)
    listing(doc, cleaner.haversine_km, "Vectorised haversine distance")
    h2(doc, "6.6 Filtering with multiple conditions")
    para(doc, f"Strong, shallow, reviewed earthquakes – the events most likely to cause damage: "
              f"(magnitude ≥ 5.0) & (depth_km < 70) & (status == 'reviewed') → {ld['filter_strong_shallow_reviewed']} events "
              "(saved to data/summary_filter_strong_shallow.csv).")
    h2(doc, "6.7 GroupBy and aggregation")
    dep = pd.read_csv(DATA / "summary_by_depth_class.csv")
    table(doc, list(dep.columns), dep.values.tolist(), "groupby('depth_class').agg(count, mean, median, std, max)")
    reg = pd.read_csv(DATA / "summary_by_region.csv").head(8)
    reg["total_energy_j"] = reg["total_energy_j"].map(lambda x: f"{x:.2e}")
    table(doc, list(reg.columns), reg.values.tolist(), "groupby('region') – 8 most active regions", font=8)
    para(doc, "Panama released by far the most energy (one M7.7 event), although Alaska had four times as many events: "
              "energy grows ~32× per magnitude unit, so a single large earthquake outweighs hundreds of small ones. "
              "Fiji's mean depth of ~539 km shows the deep Tonga–Fiji subduction zone.")
    h2(doc, "6.8 Reshaping (pivot_table and melt)")
    piv = pd.read_csv(DATA / "summary_pivot_weekday_magclass.csv")
    table(doc, list(piv.columns), piv.values.tolist(), "pivot_table: weekday × magnitude class (event counts)")
    melt = pd.read_csv(DATA / "summary_melt_weekday_magclass.csv")
    para(doc, f"melt() converts the wide table back into long format ({melt.shape[0]} rows × {melt.shape[1]} columns: "
              "weekday, mag_class, events), the shape needed for plotting libraries and SQL. Earthquakes have no "
              "weekly cycle; the higher Friday/Saturday counts are caused by aftershock sequences (Panama on Friday "
              "9 Oct, Vanuatu on Saturday 24 Oct).")
    listing(doc, cleaner.transformations, "Reshaping with pivot_table and melt", start="    # 9. reshaping",
            end="    log[\"melt_shape\"]")
    h2(doc, "6.9 Why these operations were necessary")
    bullets(doc, [
        "Missing values: SQL NOT NULL constraints and aggregations need explicit values; the chosen fills follow the meaning of null in the USGS documentation.",
        "Duplicates: the primary key would reject them, and duplicates would inflate counts and energy totals.",
        "Type conversion: datetimes enable time grouping, integers and categories save memory and give correct SQL types.",
        "Text normalisation: 'CA' and 'California' or 'Fiji' and 'south of the Fiji Islands' must be one group for regional analysis.",
        "NumPy features: depth/magnitude classes and energy answer the research questions directly.",
        "Filtering, GroupBy and reshaping produce the summary tables used in the EDA and the report.",
    ])

    # ================================================================ 7
    h1(doc, "7. SQLite3 Database Implementation")
    h2(doc, "7.1 Database and table schema")
    para(doc, "Database file: data/output.db. The schema is kept in sql/schema.sql and executed with CREATE TABLE IF "
              "NOT EXISTS, so it is safe to run repeatedly.")
    schema_sql = (ROOT / "sql" / "schema.sql").read_text()
    code_block(doc, schema_sql.split("CREATE INDEX")[0].strip(), next_listing("Table earthquakes (sql/schema.sql)"))
    h2(doc, "7.2 Primary key and uniqueness constraints")
    bullets(doc, [
        "event_id TEXT PRIMARY KEY – the USGS id is globally unique, so one row per event is guaranteed by the database itself.",
        "CHECK constraints protect ranges and allowed values (magnitude 0–10, latitude/longitude, tsunami 0/1, depth_class).",
        "NOT NULL on all required columns; indexes on event_time and region speed up the verification queries.",
        "Table load_runs (AUTOINCREMENT key) logs every load with a checksum of the whole earthquakes table.",
    ])
    h2(doc, "7.3 Data insertion process")
    para(doc, "Rows are written with executemany inside one transaction (all rows or nothing) using an UPSERT. A new "
              "event_id is inserted; if the id exists, the row is updated only when the incoming record is a newer USGS "
              "revision (later updated_time); an identical record changes nothing. This prevents duplicates and also "
              "keeps the data correct when USGS revises an event.")
    listing(doc, loader.load, "Idempotent UPSERT", start="    placeholders", end="raise RuntimeError")
    h2(doc, "7.4 SQL verification queries and results")
    para(doc, "All queries are stored in sql/verification_queries.sql and executed by the loader after every load.")
    conn = sqlite3.connect(DB := config.DB_PATH)
    blocks = (ROOT / "sql" / "verification_queries.sql").read_text().split("-- name: ")[1:]
    for block in blocks:
        name, query = block.split("\n", 1)
        if name.startswith("load_history"):
            continue
        frame = pd.read_sql_query(query.strip().rstrip(";"), conn)
        code_block(doc, query.strip())
        if len(frame):
            table(doc, list(frame.columns), frame.values.tolist(), f"Result: {name.strip()}", font=8)
        else:
            para(doc, f"Result of {name.strip()}: no rows returned (as required).")
    h2(doc, "7.5 Number of stored records")
    para(doc, f"Processed records: {stats['load']['processed']}; stored records: {stats['load']['stored']}; duplicate ids "
              f"in the database: {stats['load']['duplicate_ids_in_db']}. The numbers are equal, so every cleaned record "
              "was stored exactly once.")
    h2(doc, "7.6 Idempotency test and results")
    para(doc, "The loading stage was executed twice in a row with the same processed file (loader.run(times=2), "
              "called by main.py and by python -m src.loader --twice).")
    lr = pd.read_sql_query("SELECT run_number, rows_in_file, rows_inserted, rows_updated, rows_unchanged, rows_in_table, "
                           "table_checksum FROM load_runs ORDER BY run_number", conn)
    conn.close()
    table(doc, list(lr.columns), lr.values.tolist(), "load_runs after the double load", font=8)
    para(doc, f"The second execution inserted {load_runs[1]['rows_inserted']} rows, updated {load_runs[1]['rows_updated']} "
              f"and left all {load_runs[1]['rows_unchanged']} unchanged; the row count stayed {load_runs[1]['rows_in_table']} "
              "and the MD5 checksum of the whole table is identical before and after, so repeated execution neither "
              "created duplicates nor changed stored data.")
    code_block(doc, log_section(run_log, "[loader] load #1", "[sql] total_rows", 4).strip())

    # ================================================================ 8
    h1(doc, "8. Exploratory Data Analysis")
    para(doc, "The analysis reads the final SQLite table (python -m src.analysis), so it describes exactly what was stored.")
    h2(doc, "8.1 Dimensions, data types and descriptive statistics")
    para(doc, f"The table has {desc['rows']} rows and {desc['columns']} columns: 11 float, 5 integer, 2 datetime and "
              "14 text/categorical columns.")
    ds = pd.read_csv(DATA / "eda_descriptive_stats.csv").rename(columns={"Unnamed: 0": "variable"})
    table(doc, list(ds.columns), ds.values.tolist(), "Descriptive statistics of numerical columns", font=8)
    h2(doc, "8.2 Numerical and categorical statistics")
    bullets(doc, [
        f"Magnitude: mean {desc['magnitude_mean']}, median {desc['magnitude_median']}, std {desc['magnitude_std']}. "
        "The median is above the mean because the distribution has two groups (see Figure 2).",
        f"Depth: median {desc['depth_median_km']} km but mean {desc['depth_mean_km']} km – strongly right-skewed "
        f"(skewness {desc['skew_depth']}) because a few very deep events pull the mean up.",
        f"Correlation magnitude–significance r = {desc['corr_mag_sig']} (significance is computed mostly from "
        f"magnitude); magnitude–depth r = {desc['corr_mag_depth']} (practically no linear relation).",
    ])
    cat = summary["descriptive"]["categorical"]
    table(doc, ["Variable", "Distinct values", "Most frequent", "Share of mode"], [
        [k, cat[k]["distinct"], cat[k]["mode"], f"{cat[k]['mode_share_pct']}%"] for k in
        ["mag_type", "network", "depth_class", "mag_class", "alert", "status", "hemisphere"]
    ], "Categorical statistics", widths=[3.5, 3.5, 4.5, 5])
    h2(doc, "8.3 Grouped analysis")
    bs = pd.read_csv(DATA / "eda_by_source.csv")
    table(doc, list(bs.columns), bs.values.tolist(), "Events by reporting source (groupby on network)")
    para(doc, "Regional US networks (ak, pr, tx, nc, …) report small earthquakes (median M 2.72) close to dense station "
              "networks, while the global 'us' network mostly records M ≥ 4 events worldwide (median M 4.4). This "
              "difference in detection threshold explains several patterns in the figures below.")
    h2(doc, "8.4 Visualisations and interpretation")
    figure(doc, FIG / "fig1_magnitude_distribution.png", "Magnitude distribution (left) and cumulative "
           "frequency–magnitude relation with Gutenberg–Richter fit (right)")
    para(doc, f"Q1. The histogram is bimodal: the orange peak at M 2.5–3 comes from regional US networks, the blue "
              f"peak at M 4–5 from the global network, whose detection threshold worldwide is about M 4. Above the "
              f"completeness magnitude M 4.5 ({fig1['n_ge_mc']} events) the cumulative count falls on a straight line "
              f"in log scale, i.e. the catalogue follows the Gutenberg–Richter law log10 N = a − bM with "
              f"b = {fig1['b_value']} (maximum-likelihood estimate): each one-unit increase in magnitude makes "
              f"earthquakes about {10 ** fig1['b_value']:.0f} times rarer. The value is close to the typical global "
              "b ≈ 1; the slight excess is expected for one month of data and mixed magnitude types.",
         "Finding: ")
    figure(doc, FIG / "fig2_depth_vs_magnitude.png", "Focal depth vs magnitude coloured by depth class")
    para(doc, f"Q2. {fig2['depth_class_share_pct']['shallow']}% of events are shallow (< 70 km), "
              f"{fig2['depth_class_share_pct']['intermediate']}% intermediate and {fig2['depth_class_share_pct']['deep']}% deep. "
              "The dense horizontal line at 10 km is not a geological feature: 40% of events have depth exactly 10 km, "
              "the default value USGS assigns when depth cannot be resolved. Deep events have a higher mean magnitude "
              "(4.43 vs 3.93), but this is a detection effect – small deep earthquakes are too weak at the surface to "
              "be recorded globally, so every deep event in the data is M ≥ 4. The largest events (M ≥ 6.5) are mostly "
              "shallow, the type that causes the most damage.", "Finding: ")
    figure(doc, FIG / "fig3_daily_event_counts.png", "Daily number of earthquakes in October 2026")
    para(doc, f"Q3. On average {fig3['daily_mean']} earthquakes (M ≥ 2.5) were recorded per day (minimum "
              f"{fig3['daily_min']}). The two highest bars are aftershock sequences: on 9 October the M 7.7 Panama "
              "earthquake was followed by 68 events in Panama the same day and 39 the next day (136 events in total "
              f"that day), and the peak day {fig3['peak_day']} ({fig3['daily_max']} events) followed the M 6.8 Vanuatu "
              "earthquake with 106 Vanuatu events that day. Activity therefore clusters in time around large "
              "earthquakes rather than being uniform.", "Finding: ")
    figure(doc, FIG / "fig4_top_regions.png", "Twelve most active regions", width=14)
    para(doc, f"Q4. Alaska has the most events (655, 25% of the dataset) but the lowest mean magnitude (2.91): the "
              "Alaska Earthquake Center's dense network records small earthquakes that would go unnoticed elsewhere. "
              "Among regions recorded mainly by the global network, Vanuatu, Panama and Indonesia lead, all on "
              f"subduction zones. The 12 regions account for {fig4['top12_share_pct']}% of all events, so seismicity is "
              "highly concentrated.", "Finding: ")
    figure(doc, FIG / "fig5_epicentre_map.png", "Epicentre map (marker size ∝ magnitude, colour = depth class)")
    para(doc, "The epicentres outline the tectonic plate boundaries: the Pacific 'Ring of Fire' (Alaska–Aleutians, "
              "Japan, Indonesia, Tonga–Fiji, the Andes) and the Mid-Atlantic Ridge. Deep (green) events appear only "
              "where oceanic plates sink into the mantle – Tonga–Fiji, the Izu–Bonin–Mariana arc and South America. "
              "The closest event to Almaty was 324 km away.", "Finding: ")
    h2(doc, "8.5 Main findings")
    bullets(doc, [
        f"Magnitudes follow the Gutenberg–Richter law with b ≈ {fig1['b_value']}; small earthquakes vastly outnumber large ones.",
        "Earthquakes are concentrated on plate boundaries and in a few regions; 69% occurred in 12 regions.",
        "Most earthquakes are shallow; depth and magnitude are only weakly related (r = 0.10).",
        "Daily activity spikes after large earthquakes (aftershock sequences of Panama M 7.7 and Vanuatu M 6.8).",
        "Event counts depend strongly on the monitoring network (Alaska), which must be considered when comparing regions.",
    ])

    # ================================================================ 9
    h1(doc, "9. Pipeline Testing and Verification")
    h2(doc, "9.1 Results from each stage and comparison of record counts")
    vf = stats["verify"]["counts"]
    notes = ["", "= collected", "= published", f"+{cl['test_records_injected']} TEST rows", "",
             f"{cl['invalid_real']} real + {cl['invalid_test']} test", f"{ld['duplicate_ids']} duplicates removed", "= cleaned"]
    table(doc, ["Stage", "Records", "Note"], [[k, n, notes[i]] for i, (k, n) in enumerate(vf.items())],
          "Record counts across the pipeline (final run)", widths=[7.5, 2.5, 6.5])
    para(doc, "Explanation of the differences: Kafka transported every record (2625 → 2625 → 2625). The validator "
              "checked 2629 rows because 4 TEST rows were added on purpose; 6 rows were quarantined (2 real "
              "non-earthquake events + 4 TEST rows), leaving 2623. Cleaning found no duplicates, and all 2623 cleaned "
              "rows were stored in SQLite. Hence 2625 collected − 2 invalid real records = 2623 stored.")
    h2(doc, "9.2 Consistency checks")
    table(doc, ["Check", "Result"], [[k, "PASS" if ok else "FAIL"] for k, ok in stats["verify"]["checks"].items()],
          "Automatic consistency checks (src/verify.py)", widths=[12.5, 4])
    h2(doc, "9.3 Evidence of successful data transmission")
    para(doc, "Producer: 2625 acknowledged messages, 0 failures; consumer: 2625 messages, 0 malformed, stopped by "
              "END_OF_STREAM on all 3 partitions; consumer-group lag 0 on every partition (Section 4.8). "
              "The full console output is in report/pipeline_run_log.txt.")
    h2(doc, "9.4 Validation testing results")
    para(doc, "4 of 4 TEST records were detected, covering rules R1–R7 (Section 5.5); none of them reached the database "
              "(verification query test_records_in_db = 0).")
    h2(doc, "9.5 Database consistency verification")
    para(doc, "The set of event ids in output.db equals the set in processed_earthquakes.csv and equals the raw ids "
              "minus the two quarantined ids; there are no duplicate ids, no NULLs in required fields and no "
              "non-earthquake events (Section 7.4).")
    h2(doc, "9.6 Results of repeated execution")
    bullets(doc, [
        "Repeated load: 0 inserted, 0 updated, same checksum (Section 7.6).",
        "Repeated consumer run: the group offsets were already committed, so the consumer received 0 new messages, "
        "stopped by the idle timeout and kept the previous output (error_handling_log.txt).",
        "Repeated full pipeline: each producer run publishes a new batch with its own _run_id; the consumer reads only "
        "that batch, and the UPSERT keeps the database free of duplicates.",
    ])
    h2(doc, "9.7 Encountered errors and how they were handled")
    table(doc, ["Problem during development", "Cause", "Solution"], [
        ["Consumer received 2125 instead of 2625 messages", "an initial poll() used to wait for partition assignment "
         "fetched 500 messages that were then discarded", "replaced with a metadata request (topics(), partitions_for_topic) that reads nothing"],
        ["ImportError: NoBrokersAvailable", "kafka-python 3.x renamed connection errors",
         "catch KafkaConnectionError / KafkaTimeoutError; main.py checks the socket first"],
        ["pandas ValueError parsing datetimes", "timestamps with and without fractional seconds",
         "pd.to_datetime(..., format='ISO8601')"],
        ["'South Sandwich Islands' became 'Sandwich Islands'", "regex removed every leading direction word",
         "remove directions only when followed by 'of'"],
        ["Second consumer run emptied consumed_messages.jsonl", "file opened in write mode before knowing if messages arrive",
         "write to a temporary file, replace only if messages were received"],
        ["Homebrew could not download Kafka", "temporary DNS failure (ghcr.io)", "retried the installation"],
        ["One full run took 256 s instead of ~17 s", "slow API responses (network)", "added per-stage timing to main.py; retries with back-off already handle failures"],
    ], "Problems encountered and solutions", widths=[4.6, 5.4, 6.5], font=8)

    # ================================================================ 10
    h1(doc, "10. Conclusions")
    h2(doc, "10.1 Summary of implemented functionality")
    para(doc, "A complete, reproducible pipeline was implemented in Python modules and runs with one command in about "
              "17 seconds: paginated API collection with retries and raw-data preservation; a real Kafka broker with a "
              "3-partition topic, a JSON producer with acknowledgements and a consumer group with a defined "
              "termination condition; Pandera validation with seven rule groups, quarantine and test records; cleaning "
              "and transformation with pandas and NumPy; an idempotent SQLite load with verification queries; EDA "
              "with five figures; and an automatic verification of all record counts.")
    h2(doc, "10.2 Main analytical findings")
    para(doc, f"In October 2026 USGS recorded 2623 earthquakes of M ≥ 2.5 (about 85 per day). Their magnitudes follow "
              f"the Gutenberg–Richter law (b ≈ {fig1['b_value']}), 79% were shallow, and activity was concentrated on "
              "plate boundaries, with Alaska, Vanuatu and Panama the most active regions. The largest event was the "
              "M 7.7 Panama earthquake on 9 October, and the busiest days were aftershock sequences.")
    h2(doc, "10.3 Technical challenges and solutions")
    para(doc, "The main challenges were defining when a finite Kafka stream ends (solved with END_OF_STREAM markers "
              "on every partition plus an idle timeout), not losing messages on the consumer side (no pre-poll, manual "
              "commits after writing), turning Pandera's failure table into per-record error messages, and making the "
              "database load idempotent while still accepting USGS revisions (UPSERT with an updated_time condition).")
    h2(doc, "10.4 Project limitations")
    bullets(doc, [
        "One month of data; seasonal or long-term trends cannot be studied.",
        "Detection thresholds differ by region (dense US networks vs global coverage), so event counts are not directly comparable between regions.",
        "Magnitudes of different types (mb, ml, mww) are mixed; a strict analysis would convert them to one scale.",
        "Kafka runs as a single local broker (replication factor 1) – fine for the project, not fault-tolerant.",
        "USGS revises its catalogue, so a later re-run can return slightly different counts.",
    ])

    # ================================================================ 11
    h1(doc, "11. Individual Contributions")
    para(doc, "This is an individual project. All components were designed, implemented, tested and documented by "
              "Baizhan Zere (ID 23B031238).")
    table(doc, ["Member", "Components", "Responsibilities"], [
        ["Baizhan Zere", "api_client.py", "API selection, request parameters, paging, retries, raw data preservation"],
        ["Baizhan Zere", "producer.py, consumer.py, Kafka setup", "broker installation (KRaft), topic design, JSON serialization, termination condition, error handling"],
        ["Baizhan Zere", "validator.py", "Pandera schema, 7 rule groups, quarantine strategy, test records"],
        ["Baizhan Zere", "cleaner.py", "missing values, duplicates, types, text normalisation, NumPy, GroupBy, reshaping"],
        ["Baizhan Zere", "loader.py, sql/", "schema, constraints, UPSERT, idempotency test, verification queries"],
        ["Baizhan Zere", "analysis.py, verify.py, main.py", "EDA, figures, record-count verification, orchestration"],
        ["Baizhan Zere", "README, data dictionary, report", "documentation and reproducibility"],
    ], "Individual contributions", widths=[3, 5, 8.5], font=8.5)

    # ================================================================ 12
    h1(doc, "12. References")
    for ref in [
        "USGS. Earthquake Catalog API Documentation (FDSN Event Web Service). https://earthquake.usgs.gov/fdsnws/event/1/",
        "USGS. ComCat Documentation – Event Terms. https://earthquake.usgs.gov/data/comcat/data-eventterms.php",
        "Apache Software Foundation. Apache Kafka Documentation (4.x, KRaft). https://kafka.apache.org/documentation/",
        "kafka-python documentation. https://kafka-python.readthedocs.io/",
        "Pandera documentation. https://pandera.readthedocs.io/",
        "pandas documentation. https://pandas.pydata.org/docs/",
        "NumPy documentation. https://numpy.org/doc/",
        "Python sqlite3 module and SQLite UPSERT. https://docs.python.org/3/library/sqlite3.html, https://www.sqlite.org/lang_upsert.html",
        "Matplotlib documentation. https://matplotlib.org/stable/",
        "Gutenberg, B. & Richter, C. F. (1944). Frequency of earthquakes in California. Bulletin of the Seismological Society of America, 34(4), 185–188.",
        "Aki, K. (1965). Maximum likelihood estimate of b in the formula log N = a − bM and its confidence limits. Bulletin of the Earthquake Research Institute, 43, 237–239.",
    ]:
        doc.add_paragraph("• " + ref, style="List Paragraph").paragraph_format.space_after = Pt(2)

    # ================================================================ appendix
    h1(doc, "Appendix A. Execution procedure")
    code_block(doc, "# 1. dependencies\npython3 -m venv .venv && source .venv/bin/activate\npip install -r requirements.txt\n\n"
                    "# 2. Kafka broker (macOS / Homebrew)\nbrew install kafka\nkafka-server-start /opt/homebrew/etc/kafka/server.properties\n\n"
                    "# 3. full pipeline\npython main.py\n\n# or stage by stage\npython -m src.api_client\npython -m src.producer\n"
                    "python -m src.consumer\npython -m src.validator\npython -m src.cleaner\npython -m src.loader --twice\n"
                    "python -m src.analysis\npython -m src.verify",
               "Execution commands (details in README.md)")
    code_block(doc, log_section(run_log, "PIPELINE RECORD COUNTS", "[main] stage durations", 40).strip(),
               "Final verification output of python main.py")

    doc.save(OUT)
    print(f"saved {OUT}")


if __name__ == "__main__":
    build()
