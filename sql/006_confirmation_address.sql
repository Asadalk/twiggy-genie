-- I1: a confirmation is also bound to the delivery address the user saw in the preview.
ALTER TABLE confirmations ADD COLUMN address_hash text;
