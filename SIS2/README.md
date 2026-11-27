# SIS 2 – Earthquake Data Streaming & Validation Pipeline

**Course:** Data Collection & Preparation · **Student:** Baizhan Zere (individual project)

An end-to-end pipeline that collects real earthquake data from the **USGS Earthquake Catalog API**,
streams it through a real **Apache Kafka** broker, validates it with **Pandera**, cleans and
transforms it with **pandas / NumPy**, stores it idempotently in **SQLite3**, and performs
**exploratory data analysis** with Matplotlib.

```
USGS API ──► api_client.py ──► data/raw_data.csv + raw_api_response.json   (raw data preserved)
                │
                ▼
          producer.py ──JSON──► Kafka topic "usgs_earthquakes" (3 partitions) ──JSON──► consumer.py
                                                                                      │
                                                    data/consumed_messages.jsonl ◄────┘
                                                                │
                validator.py (Pandera, 7 rule groups, +4 TEST records) ──► invalid_records.csv (quarantine)
                                                                │
                cleaner.py (missing values, duplicates, types, text, NumPy, filter, groupby, pivot/melt)
                                                                │
                loader.py (SQLite UPSERT, PRIMARY KEY, run twice) ──► data/output.db
                                                                │
                analysis.py (EDA + 5 figures)   verify.py (record counts + 10 consistency checks)
```

## 1. Requirements

| Software | Version used | Notes |
|---|---|---|
| Python | 3.9.6 (3.9 – 3.12 should work) | |
| Java | 17+ (Homebrew installs OpenJDK automatically) | needed by Kafka |
| Apache Kafka | 4.4.0 (KRaft mode, no ZooKeeper) | Homebrew, binary download, or Docker |
| OS | macOS 15 (tested) | Linux / Windows-WSL work with the binary download |

Python packages: see `requirements.txt` (requests, pandas, numpy, pandera, kafka-python, matplotlib, seaborn, python-docx).

## 2. Install dependencies

```bash
git clone https://github.com/zere-baizhan/Data_Preparation_And_Collection-2026.git
cd Data_Preparation_And_Collection-2026/SIS2
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 3. Kafka broker setup and startup

Choose **one** option. The pipeline expects the broker at `localhost:9092`.

**Option A – macOS with Homebrew (used for this project)**
```bash
brew install kafka
# first time only: format KRaft storage (skip if meta.properties already exists)
kafka-storage format --standalone -t "$(kafka-storage random-uuid)" -c /opt/homebrew/etc/kafka/server.properties
# start the broker (keep this terminal open)
kafka-server-start /opt/homebrew/etc/kafka/server.properties
```

**Option B – any OS, binary download** (from https://kafka.apache.org/downloads)
```bash
tar -xzf kafka_2.13-4.1.0.tgz && cd kafka_2.13-4.1.0
bin/kafka-storage.sh format --standalone -t "$(bin/kafka-storage.sh random-uuid)" -c config/server.properties
bin/kafka-server-start.sh config/server.properties
```

**Option C – Docker**
```bash
docker compose up -d        # uses docker-compose.yml in this folder
```

Check that the broker answers:
```bash
kafka-topics --bootstrap-server localhost:9092 --list
```

## 4. Kafka topic configuration

The producer creates the topic automatically (`KafkaAdminClient`) if it does not exist:

| Setting | Value |
|---|---|
| Topic name | `usgs_earthquakes` |
| Partitions | 3 (message key = USGS event id) |
| Replication factor | 1 (single broker) |
| Retention | 7 days |
| Consumer group | `sis2-earthquake-consumer` |

Manual creation / inspection (optional):
```bash
kafka-topics --bootstrap-server localhost:9092 --create --topic usgs_earthquakes --partitions 3 --replication-factor 1
kafka-topics --bootstrap-server localhost:9092 --describe --topic usgs_earthquakes
kafka-consumer-groups --bootstrap-server localhost:9092 --describe --group sis2-earthquake-consumer
```

## 5. API configuration

No API key is needed. The USGS FDSN Event service is public:

- Endpoint: `https://earthquake.usgs.gov/fdsnws/event/1/query`
- Parameters: `format=geojson`, `starttime=2026-10-01`, `endtime=2026-11-01`, `minmagnitude=2.5`,
  `orderby=time-asc`, `limit=500`, `offset=1,501,1001,…` (pagination)

All settings have defaults in `src/config.py` and can be overridden with environment variables
(see `.env.example`), e.g. `export USGS_MIN_MAGNITUDE=3.0`. No credentials are stored in the repository.

## 6. Running the pipeline

**Everything at once** (Kafka must be running):
```bash
python main.py
```

**Stage by stage** (exact execution order):
```bash
python -m src.api_client        # 1. collect from USGS -> data/raw_data.csv, data/raw_api_response.json
python -m src.producer          # 2a. publish every record to Kafka as JSON
python -m src.consumer          # 2b. consume until END_OF_STREAM on all partitions -> data/consumed_messages.jsonl
python -m src.validator         # 3. Pandera validation -> validated_records.csv / invalid_records.csv
python -m src.cleaner           # 4. cleaning + transformation -> processed_earthquakes.csv, summary_*.csv
python -m src.loader --twice    # 5. load into SQLite twice (idempotency test) + SQL verification queries
python -m src.analysis          # 6. EDA statistics + figures/*.png
python -m src.verify            # 7. record-count comparison + consistency checks
```

The producer and consumer are separate scripts and can also run in two terminals at the same
time (start the consumer first; it waits up to 15 s for messages).

A single stage through the orchestrator: `python main.py --stage load` (stages: collect, produce,
consume, validate, clean, load, analyze, verify). `python main.py --keep-db` keeps the existing database.

## 7. Database generation and verification

`python -m src.loader --twice` creates `data/output.db` with the schema in `sql/schema.sql`
(`event_id TEXT PRIMARY KEY`, CHECK constraints), loads the data twice with an UPSERT, and runs every
query in `sql/verification_queries.sql`. You can also inspect the database manually:

```bash
sqlite3 data/output.db "SELECT COUNT(*) FROM earthquakes;"
sqlite3 data/output.db "SELECT event_id, COUNT(*) FROM earthquakes GROUP BY event_id HAVING COUNT(*) > 1;"
sqlite3 -header -column data/output.db "SELECT * FROM load_runs;"
```

## 8. Analysis results and figures

`python -m src.analysis` reads the final SQLite table and writes:

| Output | Content |
|---|---|
| `figures/fig1_magnitude_distribution.png` | magnitude histogram + Gutenberg–Richter b-value |
| `figures/fig2_depth_vs_magnitude.png` | focal depth vs magnitude by depth class |
| `figures/fig3_daily_event_counts.png` | daily counts with the largest events labelled |
| `figures/fig4_top_regions.png` | 12 most active regions |
| `figures/fig5_epicentre_map.png` | epicentre map (size = magnitude, colour = depth) |
| `data/analysis_summary.json`, `data/eda_*.csv` | statistics used in the report |

## 9. Expected output

With the default window (October 2026, M ≥ 2.5) a full run prints:

```
1. Collected from USGS API             2625
2. Published to Kafka                  2625   = collected
3. Consumed from Kafka                 2625   = published
4a. Checked by Pandera (+ test rows)   2629   +4 deliberately invalid TEST rows
4b. Valid records                      2623
4c. Invalid records (quarantined)         6   2 real + 4 test
5. After cleaning                      2623   0 duplicates removed
6. Stored in SQLite                    2623   = cleaned
... 10 x [PASS] ...
[verify] overall result: ALL CHECKS PASSED
```

USGS occasionally revises its catalogue (late events, deletions), so a re-run on a later date may
differ by a few records; all checks still hold because each stage uses the previous stage's output.

## 10. How to verify a successful run

1. The last line of `python main.py` is `ALL CHECKS PASSED` (exit code 0).
2. `data/pipeline_stats.json` contains the counts of every stage.
3. `data/invalid_records.csv` lists the 2 real invalid records and the 4 TEST records with their rule violations.
4. `SELECT * FROM load_runs` shows the second load with `rows_inserted = 0` and the same checksum.
5. Five PNG files exist in `figures/`.

## Repository structure

```
SIS2/
├── README.md, requirements.txt, main.py, docker-compose.yml, .env.example
├── src/            api_client, producer, consumer, validator, cleaner, loader, analysis, verify, config, stats
├── sql/            schema.sql, verification_queries.sql
├── data/           raw_data.csv, raw_api_response.json, consumed_messages.jsonl, … , output.db
├── figures/        fig1 … fig5
├── docs/           data_dictionary.md
└── report/         project_report.docx, build_report.py, pipeline_run_log.txt, error_handling_log.txt
```
