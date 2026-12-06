-- Shift handover kits: eight reference samples per leaf-growth form.
-- Sealed references are carried into every handover; withdrawn references
-- leave the library and can never be selected.
ALTER TABLE reference_shapes
    ADD COLUMN sealed boolean NOT NULL DEFAULT false,
    ADD COLUMN withdrawn_at timestamptz,
    ADD COLUMN withdrawn_by text;

CREATE TABLE sample_withdrawals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ref text NOT NULL REFERENCES reference_shapes(ref),
    batch text NOT NULL,
    actor text NOT NULL,
    reason text,
    withdrawn_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (ref)
);

CREATE TABLE handover_sets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    actor text NOT NULL,
    note text,
    average_distance double precision NOT NULL CHECK (average_distance >= 0),
    max_distance double precision NOT NULL CHECK (max_distance >= 0),
    library_count integer NOT NULL CHECK (library_count >= 24),
    sample_hash char(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE handover_set_items (
    set_id bigint NOT NULL REFERENCES handover_sets(id) ON DELETE CASCADE,
    growth_form text NOT NULL CHECK (growth_form IN ('fern','succulent','trailing')),
    ref text NOT NULL REFERENCES reference_shapes(ref),
    slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 8),
    sealed boolean NOT NULL DEFAULT false,
    PRIMARY KEY (set_id, growth_form, slot),
    UNIQUE (set_id, ref)
);
CREATE INDEX handover_set_items_form_ref ON handover_set_items(growth_form, ref);

-- Snapshot of every in-library sample's distance to the nearest selected
-- same-form sample at handover time, so later withdrawals cannot rewrite the
-- reported average / farthest distance of a sealed handover record.
CREATE TABLE handover_coverage (
    set_id bigint NOT NULL REFERENCES handover_sets(id) ON DELETE CASCADE,
    growth_form text NOT NULL CHECK (growth_form IN ('fern','succulent','trailing')),
    ref text NOT NULL REFERENCES reference_shapes(ref),
    distance double precision NOT NULL CHECK (distance >= 0),
    PRIMARY KEY (set_id, ref)
);
CREATE INDEX handover_coverage_form ON handover_coverage(set_id, growth_form);

-- Judgments accepted against a handover kit stay pinned to that kit even when
-- the worker records the result after a later handover.
ALTER TABLE shape_assessments
    ADD COLUMN handover_code text REFERENCES handover_sets(code);
