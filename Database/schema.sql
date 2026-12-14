CREATE DOMAIN amount AS NUMERIC CHECK (VALUE >= 0 AND VALUE < 'Infinity'::numeric);

CREATE TABLE employee (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL
);

CREATE TABLE game (
    id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    is_own BOOLEAN NOT NULL, steam_appid BIGINT UNIQUE CHECK (steam_appid > 0),
    release_date DATE, monetization TEXT NOT NULL
);

CREATE TABLE request (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES employee,
    question TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL,
    deadline DATE, status TEXT NOT NULL CHECK (status IN
        ('new','parameters_pending','agreed','in_progress','accepted','rejected')),
    decision_note TEXT
);

CREATE TABLE analysis (
    id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES request,
    version INTEGER NOT NULL CHECK (version > 0), analyst_id TEXT NOT NULL REFERENCES employee,
    kind TEXT NOT NULL CHECK (kind IN ('market','product')),
    niche_key TEXT, niche_name TEXT, niche_definition TEXT, niche_platform TEXT,
    criteria TEXT NOT NULL, method TEXT NOT NULL, as_of_at TIMESTAMPTZ NOT NULL,
    period_start DATE, period_end DATE, timezone TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft','agreed','in_progress','validated','frozen')),
    parameters JSONB NOT NULL, input_hash TEXT NOT NULL,
    UNIQUE (request_id, version),
    CHECK ((period_start IS NULL) = (period_end IS NULL)),
    CHECK (period_start <= period_end),
    CHECK (kind <> 'product' OR period_start IS NOT NULL),
    CHECK (kind <> 'market' OR
        (niche_key IS NOT NULL AND niche_name IS NOT NULL AND niche_definition IS NOT NULL AND niche_platform IS NOT NULL))
);

CREATE TABLE analysis_game (
    analysis_id TEXT REFERENCES analysis, game_id TEXT REFERENCES game,
    role TEXT NOT NULL CHECK (role IN ('target','competitor')),
    selection_reason TEXT NOT NULL, approved BOOLEAN NOT NULL, included BOOLEAN NOT NULL,
    PRIMARY KEY (analysis_id, game_id), CHECK (NOT included OR approved)
);
CREATE UNIQUE INDEX one_target ON analysis_game (analysis_id) WHERE role = 'target' AND included;

CREATE TABLE source (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('internal','external')), base_url TEXT
);

CREATE TABLE dataset (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES source,
    collector_id TEXT NOT NULL REFERENCES employee, obtained_at TIMESTAMPTZ NOT NULL,
    locator TEXT NOT NULL, content_hash TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('market','player_day')),
    origin TEXT NOT NULL CHECK (origin IN ('public','first_party','synthetic')),
    coverage_start DATE, coverage_end DATE, timezone TEXT, currency TEXT,
    completeness TEXT NOT NULL CHECK (completeness IN ('confirmed','incomplete','unknown')),
    quality_note TEXT, minor_per_major INTEGER CHECK (minor_per_major IN (1,10,100,1000)),
    CHECK ((coverage_start IS NULL) = (coverage_end IS NULL)),
    CHECK (coverage_start <= coverage_end),
    CHECK (kind <> 'player_day' OR
        (coverage_start IS NOT NULL AND timezone IS NOT NULL AND currency IS NOT NULL AND minor_per_major IS NOT NULL)),
    CHECK (currency <> 'RUB' OR minor_per_major = 100)
);

CREATE TABLE analysis_dataset (
    analysis_id TEXT REFERENCES analysis, dataset_id TEXT REFERENCES dataset,
    usage_note TEXT, PRIMARY KEY (analysis_id, dataset_id)
);

CREATE TABLE metric (
    id TEXT PRIMARY KEY, code TEXT NOT NULL, version TEXT NOT NULL,
    name TEXT NOT NULL, scope TEXT NOT NULL CHECK (scope IN ('market','product')),
    unit TEXT NOT NULL CHECK (unit IN ('count','currency','percent','ratio')),
    definition TEXT NOT NULL, UNIQUE (code, version, scope)
);

CREATE TABLE market_value (
    id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES dataset,
    game_id TEXT NOT NULL REFERENCES game, metric_id TEXT NOT NULL REFERENCES metric,
    observed_at TIMESTAMPTZ NOT NULL, period_start DATE, period_end DATE,
    region TEXT, currency TEXT, value amount,
    availability TEXT NOT NULL CHECK (availability IN ('available','unavailable')),
    is_estimate BOOLEAN NOT NULL, method_note TEXT, source_locator TEXT, method_version TEXT NOT NULL,
    CHECK ((availability = 'available') = (value IS NOT NULL)),
    CHECK ((period_start IS NULL) = (period_end IS NULL)), CHECK (period_start <= period_end),
    UNIQUE NULLS NOT DISTINCT
        (dataset_id, game_id, metric_id, observed_at, period_start, period_end, region, currency, method_version)
);

CREATE TABLE review (
    id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES dataset, game_id TEXT NOT NULL REFERENCES game,
    external_key TEXT NOT NULL, published_at TIMESTAMPTZ NOT NULL, language TEXT,
    recommended BOOLEAN, text TEXT NOT NULL, source_locator TEXT, topics_coded BOOLEAN NOT NULL,
    UNIQUE (dataset_id, game_id, external_key)
);

CREATE TABLE player (
    id TEXT PRIMARY KEY, game_id TEXT NOT NULL REFERENCES game, external_key TEXT NOT NULL,
    UNIQUE (game_id, external_key)
);

CREATE TABLE player_dataset (
    dataset_id TEXT REFERENCES dataset, player_id TEXT REFERENCES player, registered_on DATE NOT NULL,
    PRIMARY KEY (dataset_id, player_id)
);

CREATE TABLE player_day (
    dataset_id TEXT, player_id TEXT, day DATE NOT NULL, revenue amount NOT NULL,
    PRIMARY KEY (dataset_id, player_id, day),
    FOREIGN KEY (dataset_id, player_id) REFERENCES player_dataset
);

CREATE TABLE result (
    id TEXT PRIMARY KEY, context_id TEXT NOT NULL, analysis_id TEXT NOT NULL REFERENCES analysis,
    context_key TEXT NOT NULL, game_id TEXT REFERENCES game, period_start DATE, period_end DATE,
    segment TEXT NOT NULL, cohort_rule TEXT, currency TEXT, source_id TEXT REFERENCES source,
    method_version TEXT, metric_id TEXT NOT NULL REFERENCES metric, value amount,
    state TEXT NOT NULL CHECK (state IN ('value','no_data','not_observed','undefined')),
    numerator amount, denominator amount, is_estimate BOOLEAN NOT NULL, note TEXT,
    UNIQUE (context_id, metric_id), CHECK ((state = 'value') = (value IS NOT NULL)),
    CHECK ((period_start IS NULL) = (period_end IS NULL)), CHECK (period_start <= period_end)
);

CREATE TABLE finding (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL REFERENCES analysis, game_id TEXT REFERENCES game,
    text TEXT NOT NULL, recommendation TEXT, is_hypothesis BOOLEAN NOT NULL
);

CREATE TABLE finding_dataset (
    finding_id TEXT REFERENCES finding, dataset_id TEXT REFERENCES dataset,
    evidence_note TEXT NOT NULL, PRIMARY KEY (finding_id, dataset_id)
);

CREATE TABLE report (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL REFERENCES analysis, version INTEGER NOT NULL CHECK (version > 0),
    created_at TIMESTAMPTZ NOT NULL, status TEXT NOT NULL CHECK (status IN ('draft','submitted','accepted','rejected')),
    reviewed_by TEXT REFERENCES employee, reviewed_at TIMESTAMPTZ, artifact_locator TEXT NOT NULL,
    decision_note TEXT, input_sha256 TEXT, input_snapshot_locator TEXT,
    UNIQUE (analysis_id, version),
    CHECK ((status IN ('accepted','rejected')) = (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
    CHECK ((reviewed_by IS NULL) = (reviewed_at IS NULL))
);

CREATE TABLE report_result (
    report_id TEXT REFERENCES report, result_id TEXT REFERENCES result,
    display_order INTEGER NOT NULL CHECK (display_order >= 0),
    PRIMARY KEY (report_id, result_id), UNIQUE (report_id, display_order)
);

CREATE TABLE topic (
    id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL
);

CREATE TABLE review_topic (
    review_id TEXT REFERENCES review, topic_id TEXT REFERENCES topic,
    PRIMARY KEY (review_id, topic_id)
);

CREATE INDEX daily_date ON player_day (day);
CREATE INDEX result_analysis ON result (analysis_id);

CREATE FUNCTION check_links() RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE a analysis; d dataset; m metric; reg DATE; own BOOLEAN;
BEGIN
    IF TG_TABLE_NAME = 'player_dataset' THEN
        SELECT is_own INTO own FROM player p JOIN game g ON g.id=p.game_id WHERE p.id=NEW.player_id;
        SELECT * INTO d FROM dataset WHERE id=NEW.dataset_id;
        IF NOT own OR d.kind <> 'player_day' THEN RAISE EXCEPTION 'Регистрация требует собственной игры и дневного набора'; END IF;
    ELSIF TG_TABLE_NAME = 'player_day' THEN
        SELECT * INTO d FROM dataset WHERE id=NEW.dataset_id;
        SELECT registered_on INTO reg FROM player_dataset WHERE dataset_id=NEW.dataset_id AND player_id=NEW.player_id;
        IF NEW.day < reg OR NEW.day NOT BETWEEN d.coverage_start AND d.coverage_end
            OR NEW.revenue*d.minor_per_major <> trunc(NEW.revenue*d.minor_per_major)
        THEN RAISE EXCEPTION 'День, регистрация или точность платежа'; END IF;
    ELSIF TG_TABLE_NAME = 'market_value' THEN
        SELECT * INTO d FROM dataset WHERE id=NEW.dataset_id;
        SELECT * INTO m FROM metric WHERE id=NEW.metric_id;
        IF d.kind <> 'market' OR m.scope <> 'market' OR NEW.observed_at > d.obtained_at
            OR (m.code='price' AND NEW.region IS NULL)
            OR ((m.unit='currency') <> (NEW.currency IS NOT NULL))
            OR (d.source_id='Gamalytic' AND m.code IN ('sales','revenue') AND NOT NEW.is_estimate)
        THEN RAISE EXCEPTION 'Контекст рыночного наблюдения'; END IF;
    ELSIF TG_TABLE_NAME = 'review_topic' THEN
        IF NOT (SELECT topics_coded FROM review WHERE id=NEW.review_id)
        THEN RAISE EXCEPTION 'Отзыв не размечен'; END IF;
    ELSIF TG_TABLE_NAME = 'report_result' THEN
        IF (SELECT analysis_id FROM report WHERE id=NEW.report_id) IS DISTINCT FROM
           (SELECT analysis_id FROM result WHERE id=NEW.result_id)
        THEN RAISE EXCEPTION 'Результат из другой версии анализа'; END IF;
    ELSIF TG_TABLE_NAME = 'finding_dataset' THEN
        IF NOT EXISTS (SELECT 1 FROM finding f JOIN analysis_dataset ad ON ad.analysis_id=f.analysis_id
            WHERE f.id=NEW.finding_id AND ad.dataset_id=NEW.dataset_id)
        THEN RAISE EXCEPTION 'Основание не входит в анализ'; END IF;
    ELSIF TG_TABLE_NAME IN ('result','finding') THEN
        SELECT * INTO a FROM analysis WHERE id=NEW.analysis_id FOR UPDATE;
        IF NEW.game_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM analysis_game
            WHERE analysis_id=NEW.analysis_id AND game_id=NEW.game_id)
        THEN RAISE EXCEPTION 'Игра не входит в анализ'; END IF;
        IF TG_TABLE_NAME='result' THEN
            SELECT * INTO m FROM metric WHERE id=NEW.metric_id;
            IF m.scope <> a.kind THEN RAISE EXCEPTION 'Показатель другого вида анализа'; END IF;
            IF EXISTS (SELECT 1 FROM result r WHERE r.id<>NEW.id AND
                (r.context_id=NEW.context_id OR (r.analysis_id=NEW.analysis_id AND r.context_key=NEW.context_key)) AND
                ROW(r.context_id,r.analysis_id,r.context_key,r.game_id,r.period_start,r.period_end,r.segment,r.cohort_rule,r.currency,r.source_id,r.method_version)
                IS DISTINCT FROM ROW(NEW.context_id,NEW.analysis_id,NEW.context_key,NEW.game_id,NEW.period_start,NEW.period_end,NEW.segment,NEW.cohort_rule,NEW.currency,NEW.source_id,NEW.method_version))
            THEN RAISE EXCEPTION 'Противоречивый контекст результата'; END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['player_dataset','player_day','market_value','review_topic','report_result','finding_dataset','result','finding'] LOOP
        EXECUTE format('CREATE TRIGGER validate_links BEFORE INSERT OR UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION check_links()', t);
    END LOOP;
END $$;

CREATE FUNCTION protect_snapshot() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Сохранённые снимки и результаты неизменяемы; создайте новую версию';
END $$;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['dataset','market_value','review','review_topic','player_dataset','player_day','result','report_result'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_snapshot BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION protect_snapshot()', t);
    END LOOP;
END $$;
