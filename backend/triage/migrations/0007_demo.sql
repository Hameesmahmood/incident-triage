-- The one account behind "Open the demo". Anyone can be it, so it may look and never change anything.
ALTER TABLE users ADD COLUMN is_visitor boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX users_one_visitor ON users (is_visitor) WHERE is_visitor;
