-- Services keep the order they joined in, so each keeps its colour in the app when another one starts reporting.
ALTER TABLE services ADD COLUMN first_seen timestamptz NOT NULL DEFAULT now();
