-- Proof-of-concept sign-in: /users AUTH sets authenticated and authenticated_until; LOGOUT clears them.
-- authenticated_until moves forward whenever the user makes a request (X-User) while still authenticated.

ALTER TABLE users
  ADD COLUMN authenticated       BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN authenticated_until DATETIME(3) NULL;
