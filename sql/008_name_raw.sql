-- Names are sanitised at seed time like descriptions. The original stays here: for audit, and because the
-- allergen and diet rules also read the name (cleaning must never remove a warning word). Never sent to clients.
ALTER TABLE restaurants ADD COLUMN name_raw text;
ALTER TABLE dishes ADD COLUMN name_raw text;
