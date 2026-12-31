-- Versioned M3 Migration-Derived 7-Table Compatibility Fixture
-- Derived directly from secondlayer PG 18 pg_dump (migrations 0001..0249) for:
--   blocks, transactions, webhooks, webhook_outbox, webhook_deliveries, contracts, chain_reorgs
-- Preconditions for unmodified secondlayer gate runs:
--   DATABASE_URL="postgres://postgres:postgres@127.0.0.1:<port>/main"
--   SECONDLAYER_SECRETS_KEY="0000000000000000000000000000000000000000000000000000000000000000"

CREATE TABLE public.blocks (
    height bigint NOT NULL,
    hash text NOT NULL,
    parent_hash text NOT NULL,
    burn_block_height bigint NOT NULL,
    "timestamp" bigint NOT NULL,
    canonical boolean DEFAULT true NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    burn_block_hash text,
    index_block_hash text,
    tx_count integer,
    event_count integer
);

CREATE TABLE public.transactions (
    tx_id text NOT NULL,
    block_height bigint NOT NULL,
    type text NOT NULL,
    sender text NOT NULL,
    status text NOT NULL,
    contract_id text,
    function_name text,
    raw_tx text NOT NULL,
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    tx_index integer DEFAULT 0 NOT NULL,
    function_args jsonb,
    raw_result text
);

CREATE TABLE public.webhooks (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    account_id text NOT NULL,
    project_id uuid,
    name text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    format text DEFAULT 'standard-webhooks'::text NOT NULL,
    url text NOT NULL,
    signing_secret_enc bytea NOT NULL,
    auth_config jsonb DEFAULT '{}'::jsonb NOT NULL,
    max_retries integer DEFAULT 7 NOT NULL,
    timeout_ms integer DEFAULT 10000 NOT NULL,
    concurrency integer DEFAULT 4 NOT NULL,
    circuit_failures integer DEFAULT 0 NOT NULL,
    circuit_opened_at timestamp with time zone,
    last_delivery_at timestamp with time zone,
    last_success_at timestamp with time zone,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    kind text DEFAULT 'chain'::text NOT NULL,
    triggers jsonb NOT NULL,
    receiver_cert_expires_at timestamp with time zone,
    receiver_cert_checked_at timestamp with time zone,
    pause_reason text,
    outbox_gap_from bigint,
    outbox_gap_to bigint,
    CONSTRAINT webhooks_kind_shape CHECK ((kind = 'chain'::text)),
    CONSTRAINT webhooks_pause_reason_check CHECK ((((status = 'paused'::text) = (pause_reason IS NOT NULL)) AND ((pause_reason IS NULL) OR (pause_reason = ANY (ARRAY['user'::text, 'circuit'::text, 'plan'::text]))))),
    CONSTRAINT webhooks_status_check CHECK ((status = ANY (ARRAY['active'::text, 'paused'::text])))
);

CREATE TABLE public.webhook_outbox (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    webhook_id uuid NOT NULL,
    block_height bigint NOT NULL,
    tx_id text,
    row_pk jsonb NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    dedup_key text NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    is_replay boolean DEFAULT false NOT NULL,
    delivered_at timestamp with time zone,
    failed_at timestamp with time zone,
    locked_by text,
    locked_until timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    kind text DEFAULT 'chain'::text NOT NULL,
    last_error text,
    block_time timestamp with time zone,
    replay_id text,
    dead_reason text,
    block_hash text,
    rolled_back_at timestamp with time zone,
    CONSTRAINT webhook_outbox_dead_reason_check CHECK ((((status = 'dead'::text) = (dead_reason IS NOT NULL)) AND ((dead_reason IS NULL) OR (dead_reason = ANY (ARRAY['exhausted'::text, 'orphaned'::text]))))),
    CONSTRAINT webhook_outbox_kind_chain CHECK ((kind = 'chain'::text)),
    CONSTRAINT webhook_outbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'delivered'::text, 'dead'::text])))
);

CREATE TABLE public.webhook_deliveries (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    outbox_id uuid,
    webhook_id uuid NOT NULL,
    attempt integer NOT NULL,
    status_code integer,
    response_headers jsonb,
    response_body text,
    error_message text,
    duration_ms integer,
    dispatched_at timestamp with time zone DEFAULT now() NOT NULL,
    tx_id text,
    block_height bigint,
    block_time timestamp with time zone,
    event_index integer
);

CREATE TABLE public.chain_reorgs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    detected_at timestamp with time zone DEFAULT now() NOT NULL,
    fork_point_height bigint NOT NULL,
    old_index_block_hash text,
    new_index_block_hash text,
    orphaned_from_height bigint NOT NULL,
    orphaned_from_event_index integer NOT NULL,
    orphaned_to_height bigint NOT NULL,
    orphaned_to_event_index integer NOT NULL,
    new_canonical_height bigint NOT NULL,
    new_canonical_event_index integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.contracts (
    contract_id text NOT NULL,
    deployer text NOT NULL,
    block_height bigint NOT NULL,
    canonical boolean DEFAULT true NOT NULL,
    abi jsonb,
    declared_traits text[] DEFAULT '{}'::text[] NOT NULL,
    inferred_standards text[] DEFAULT '{}'::text[] NOT NULL,
    abi_status text DEFAULT 'pending'::text NOT NULL,
    abi_fetched_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    abi_attempts integer DEFAULT 0 NOT NULL,
    abi_next_attempt_at timestamp with time zone,
    CONSTRAINT contracts_abi_status_check CHECK ((abi_status = ANY (ARRAY['pending'::text, 'fetched'::text, 'unparseable'::text, 'failed'::text])))
);

ALTER TABLE ONLY public.blocks
    ADD CONSTRAINT blocks_pkey PRIMARY KEY (height);

ALTER TABLE ONLY public.transactions
    ADD CONSTRAINT transactions_pkey PRIMARY KEY (tx_id);

ALTER TABLE ONLY public.webhooks
    ADD CONSTRAINT webhooks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.webhooks
    ADD CONSTRAINT webhooks_account_id_name_key UNIQUE (account_id, name);

ALTER TABLE ONLY public.webhook_outbox
    ADD CONSTRAINT webhook_outbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.webhook_outbox
    ADD CONSTRAINT webhook_outbox_webhook_id_dedup_key_key UNIQUE (webhook_id, dedup_key);

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.chain_reorgs
    ADD CONSTRAINT chain_reorgs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.contracts
    ADD CONSTRAINT contracts_pkey PRIMARY KEY (contract_id);

CREATE INDEX blocks_canonical_height_idx ON public.blocks USING btree (canonical, height);
CREATE INDEX blocks_hash_idx ON public.blocks USING btree (hash);
CREATE INDEX transactions_contract_id_idx ON public.transactions USING btree (contract_id);
CREATE UNIQUE INDEX transactions_height_tx_index_uniq ON public.transactions USING btree (block_height, tx_index);
CREATE INDEX transactions_sender_idx ON public.transactions USING btree (sender);
CREATE INDEX transactions_smart_contract_idx ON public.transactions USING btree (contract_id) WHERE (type = 'smart_contract'::text);
CREATE INDEX webhooks_account_idx ON public.webhooks USING btree (account_id);
CREATE INDEX outbox_dispatch_idx ON public.webhook_outbox USING btree (status, next_attempt_at, is_replay) WHERE (status = 'pending'::text);
CREATE INDEX outbox_sub_idx ON public.webhook_outbox USING btree (webhook_id, created_at DESC);
CREATE INDEX webhook_outbox_chain_height_idx ON public.webhook_outbox USING btree (block_height) WHERE (kind = 'chain'::text);
CREATE INDEX deliveries_sub_idx ON public.webhook_deliveries USING btree (webhook_id, dispatched_at DESC);
CREATE INDEX webhook_deliveries_outbox_id_idx ON public.webhook_deliveries USING btree (outbox_id);
CREATE INDEX webhook_deliveries_tx_idx ON public.webhook_deliveries USING btree (webhook_id, tx_id) WHERE (tx_id IS NOT NULL);
CREATE INDEX chain_reorgs_detected_at_idx ON public.chain_reorgs USING btree (detected_at);
CREATE INDEX chain_reorgs_orphaned_range_idx ON public.chain_reorgs USING btree (orphaned_from_height, orphaned_from_event_index, orphaned_to_height, orphaned_to_event_index);
CREATE INDEX contracts_block_height_idx ON public.contracts USING btree (block_height) WHERE canonical;
CREATE INDEX contracts_declared_traits_idx ON public.contracts USING gin (declared_traits);
CREATE INDEX contracts_inferred_standards_idx ON public.contracts USING gin (inferred_standards);

ALTER TABLE ONLY public.transactions
    ADD CONSTRAINT transactions_block_height_fkey FOREIGN KEY (block_height) REFERENCES public.blocks(height);

ALTER TABLE ONLY public.webhook_outbox
    ADD CONSTRAINT webhook_outbox_webhook_id_fkey FOREIGN KEY (webhook_id) REFERENCES public.webhooks(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_outbox_id_fkey FOREIGN KEY (outbox_id) REFERENCES public.webhook_outbox(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_webhook_id_fkey FOREIGN KEY (webhook_id) REFERENCES public.webhooks(id) ON DELETE CASCADE;
