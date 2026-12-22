-- I6: when the server first refused this confirmation and asked for a second yes.
-- acknowledge_high_value is honoured only in a request that starts after this moment.
ALTER TABLE confirmations ADD COLUMN extra_asked_at timestamptz;
