-- 1. Keep every fetched header (JSON list of [name, value]) so future parsing
--    changes can be re-derived locally instead of re-fetching from Gmail.
ALTER TABLE messages ADD COLUMN raw_headers TEXT;

-- 2. Apply PARSE_VERSION 3 (trust only Gmail's topmost Authentication-Results
--    header) to rows cached at version 2, without re-fetching them.
--    Version 2 joined all such headers with "\n". If any header looks folded
--    across lines (newline followed by whitespace), the split is ambiguous:
--    leave the row at version 2 so the next scan re-fetches it.
UPDATE messages
SET auth_results = CASE
        WHEN instr(auth_results, char(10)) > 0
            THEN substr(auth_results, 1, instr(auth_results, char(10)) - 1)
        ELSE auth_results
    END,
    schema = 3
WHERE schema = 2
  AND instr(auth_results, char(10) || ' ') = 0
  AND instr(auth_results, char(10) || char(9)) = 0;

UPDATE messages
SET auth_results = ''
WHERE schema = 3 AND lower(ltrim(auth_results)) NOT LIKE 'mx.google.com%';
