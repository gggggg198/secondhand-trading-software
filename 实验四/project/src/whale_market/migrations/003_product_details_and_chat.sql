ALTER TABLE product
    ADD COLUMN summary TEXT NOT NULL DEFAULT '' CHECK (char_length(summary) <= 160);

ALTER TABLE product_image
    ADD COLUMN kind TEXT NOT NULL DEFAULT 'gallery' CHECK (kind IN ('gallery', 'detail')),
    DROP CONSTRAINT product_image_pkey,
    ADD PRIMARY KEY (product_id, kind, position);

CREATE TABLE conversation (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id BIGINT NOT NULL REFERENCES product(id),
    buyer_id BIGINT NOT NULL REFERENCES account(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (product_id, buyer_id),
    UNIQUE (id, product_id, buyer_id)
);
CREATE INDEX conversation_by_buyer ON conversation (buyer_id, id DESC);

CREATE TABLE chat_message (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversation(id),
    sender_id BIGINT NOT NULL REFERENCES account(id),
    submission_key UUID NOT NULL,
    body TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 1000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (conversation_id, sender_id, submission_key)
);
CREATE INDEX chat_message_history ON chat_message (conversation_id, id DESC);

ALTER TABLE reservation
    ADD COLUMN conversation_id BIGINT,
    ADD FOREIGN KEY (conversation_id, product_id, buyer_id)
        REFERENCES conversation(id, product_id, buyer_id);
CREATE INDEX reservation_offer_history ON reservation (conversation_id, id DESC)
    WHERE conversation_id IS NOT NULL;
