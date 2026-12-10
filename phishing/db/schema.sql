-- Schema of the phishing service (TFI stage 4).
--
-- Idempotent: applying it again changes nothing, so it can run on every deploy.
-- It is applied by `python -m db.migrate` (a Kubernetes Job in the cluster), never by the API: several replicas starting together would race.
-- Plain SQL compatible with PostgreSQL 16+; production runs 18.

-- Every model version of the registry and its lifecycle.
CREATE TABLE IF NOT EXISTS model_versions (
    version          text PRIMARY KEY CHECK (version ~ '^v[0-9]{8}_[0-9]{6}$'),
    created_at       timestamptz NOT NULL,
    algorithm        text NOT NULL,
    dataset_file     text NOT NULL,
    dataset_sha256   text NOT NULL,
    test_metrics     jsonb NOT NULL,
    controls_passed  boolean NOT NULL,
    status           text NOT NULL DEFAULT 'candidate'
                     CHECK (status IN ('candidate', 'active', 'retired')),
    promoted_at      timestamptz,
    registered_at    timestamptz NOT NULL DEFAULT now()
);
-- At most one active version at any time.
CREATE UNIQUE INDEX IF NOT EXISTS model_versions_one_active
    ON model_versions (status) WHERE status = 'active';

-- Every training run, also the ones whose model was not promoted.
CREATE TABLE IF NOT EXISTS training_runs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    algorithm     text NOT NULL,
    params        jsonb NOT NULL DEFAULT '{}',
    dataset_file  text,
    status        text NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'promoted', 'rejected', 'failed')),
    version       text REFERENCES model_versions (version),
    reason        text
);

-- Every scored domain. Only the normalized hostname is kept, never the full URL a client sent: paths and queries may carry personal data or tokens.
-- No foreign key to model_versions on purpose: a prediction must never fail because a version row is missing.
CREATE TABLE IF NOT EXISTS predictions (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    checked_at          timestamptz NOT NULL DEFAULT now(),
    source              text NOT NULL CHECK (source IN ('api', 'stream')),
    client              text NOT NULL,
    model_version       text NOT NULL,
    hostname            text NOT NULL,
    registrable_domain  text NOT NULL,
    score               real NOT NULL CHECK (score BETWEEN 0 AND 1),
    threshold           real NOT NULL CHECK (threshold BETWEEN 0 AND 1),
    is_phishing         boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS predictions_hostname ON predictions (hostname, checked_at);
CREATE INDEX IF NOT EXISTS predictions_checked_at ON predictions (checked_at);

-- Labels that arrive later: a domain published by a phishing feed (or marked by hand). They are the unseen data to evaluate new models (stage 10).
CREATE TABLE IF NOT EXISTS late_labels (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hostname      text NOT NULL,
    is_phishing   boolean NOT NULL,
    source        text NOT NULL,          -- openphish, phishtank, manual, ...
    observed_at   timestamptz NOT NULL,   -- when the source published it
    collected_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (hostname, source)
);

-- Anticipation: how long before a feed published a phishing domain we had already flagged it (positive lead_time = we were first).
CREATE OR REPLACE VIEW anticipation AS
SELECT l.hostname,
       l.source,
       l.observed_at,
       f.first_flagged_at,
       l.observed_at - f.first_flagged_at AS lead_time
FROM late_labels AS l
JOIN (SELECT hostname, min(checked_at) AS first_flagged_at
      FROM predictions
      WHERE is_phishing
      GROUP BY hostname) AS f USING (hostname)
WHERE l.is_phishing;

-- DNS enrichment of the stream's flagged domains (stage 5, stream/enrich.py).
-- NULL = not looked up yet. Added with IF NOT EXISTS so the file stays idempotent.
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS resolves boolean;     -- has an A or AAAA record
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS has_mx boolean;       -- registrable domain receives mail
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS enriched_at timestamptz;
CREATE INDEX IF NOT EXISTS predictions_to_enrich ON predictions (checked_at)
    WHERE source = 'stream' AND is_phishing AND enriched_at IS NULL;

-- Stage 10: the first load of a feed is a baseline: those domains were published before we
-- started watching, so the anticipation view ignores them (it would report leads we never had).
ALTER TABLE late_labels ADD COLUMN IF NOT EXISTS baseline boolean NOT NULL DEFAULT false;
CREATE OR REPLACE VIEW anticipation AS
SELECT l.hostname,
       l.source,
       l.observed_at,
       f.first_flagged_at,
       l.observed_at - f.first_flagged_at AS lead_time
FROM late_labels AS l
JOIN (SELECT hostname, min(checked_at) AS first_flagged_at
      FROM predictions
      WHERE is_phishing
      GROUP BY hostname) AS f USING (hostname)
WHERE l.is_phishing AND NOT l.baseline;
