# 🪙 gold

**Personal Accounting meets TUI**

A personal double-entry accounting tool with a terminal UI. gold pulls
transactions from your banks, brokers and order emails into a local SQLite
database, then helps you balance each one against the right accounts. It
learns from what you've already balanced, so it can suggest the other side of
a transaction, and balance it automatically once it's sure.

Everything stays on your machine. Every change is recorded in an append-only
journal that the database can be rebuilt from at any time.

## Features

- **Terminal UI** built on [Textual](https://textual.textualize.io/): browse
  the account tree and postings, search, filter by date, and add, edit, copy
  or delete transactions. It can also run in a browser (`gold web`).
- **Importers**
    - `csv`: generic CSV statements, with configurable column mappings.
    - `truelayer`: UK Open Banking through [TrueLayer](https://truelayer.com/),
      covering current accounts, credit cards and pending transactions.
    - `ii`, `freetrade`, `fidelity`, `investengine`: brokers, scraped with
      Playwright using logins kept in Bitwarden or Bramble.
    - `trading212`: Trading 212 through its API.
    - `email`: order confirmation emails (Amazon, eBay, Screwfix, and others)
      read from an mbox and itemised by an LLM. Messages can be archived once
      they've been imported.
    - `accounts`: sets account open and close dates from a CSV.
- **Balancing plugins** suggest the other side of an unbalanced transaction:
    - `similar`: previous transactions with the same account, payee and
      description.
    - `ml`: a scikit-learn classifier trained on your balanced history.
    - `pairings`: a matching opposite amount within a few days, such as a
      transfer between your own accounts.

    Recurring transactions that `similar` is certain about are balanced
    automatically after each import.

- **Rules** tidy up payees and descriptions as transactions are imported.
- **A journal** of every change. It can be listed, replayed, or edited to
  drop entries or rename accounts, then rebuilt with integrity checks.

## Installation

gold needs Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/barnybug/gold.git
cd gold
uv sync
```

Only the browser-based importers need a Chromium build for Playwright:

```sh
uv run playwright install chromium
```

## Configuration

gold reads `~/.config/gold/gold.toml`. Here's a minimal example:

```toml
data = "~/accounts/data"            # database, journal and importer state
documents = "~/accounts/documents"  # imported files are archived here
default_currency = "GBP"

[balance]
plugins = ["similar", "ml", "pairings"]

[credentials]
plugin = "bitwarden"                # or "bramble"; where broker logins are kept

# A bank's CSV export, matched by a glob
[[importers]]
module = "csv"
source = "~/Downloads/statement-*.csv"
account = "Assets:Bank:Current"
archive = true

[importers.csv]
date = "Date"
description = "Description"
amount = "Amount"
dayfirst = true

# Open Banking through TrueLayer
[truelayer]
client_id = "..."
client_secret = "..."

[[importers]]
module = "truelayer"
source = "mybank"

[importers.accounts]
"Current Account" = "Assets:Bank:Current"  # matched against the bank's account name
Liability = "Liabilities:CreditCard"

# Order emails delivered to an mbox
[[importers]]
module = "email"
source = "~/Mail/orders.mbox"
account = "Assets:Orders"
archive = true

# Rules run on each imported posting, in order
[rules.tidy-card-payments]
description = { regex = "^CARD PAYMENT TO (.*?) ON" }
set_payee = "\\1"
```

Keep this file private, since it holds your TrueLayer credentials and account
names.

Notes:

- **CSV**: for each field (`date`, `description`, `payee`, `amount`,
  `debit`, `currency`, `balance`, and so on), the `csv` table gives the
  column it comes from. Leave the table out to use the default column
  guesses. `dayfirst`, `negate` and `skiprows` handle different date and
  sign conventions.
- **Brokers**: browser importers look up their login with the
  `credentials` plugin. The entry should be named `"<module> <source>"`, such
  as `ii alice`.
    - `bitwarden` (the default) uses the `bw` CLI. Log in once with
      `bw login`. A session in `BW_SESSION` is used if it's still current.
    - `bramble` uses the `bramble` CLI and its selected vault. If gold
      unlocks the vault, it locks it again on exit.

  If the vault is locked, gold asks for its master password.

  Each one keeps a browser profile in `~/.local/share/gold/browser`, so that
  the broker sees the same browser each time. Profiles hold login sessions, so
  keep them private. Delete one to start afresh.
- **TrueLayer**: the first import opens a browser to authorise access. The
  callback goes to `http://localhost:3000/callback`, so add that redirect URI
  to your TrueLayer app.
- **Email and LLMs**: the email importer needs `OPENROUTER_API_KEY` set.
  Each email's text is sent to OpenRouter to be parsed.
- **Automatic imports**: set `manual = true` on an importer to leave it out
  of "Run imports" in the UI.

## Usage

```sh
gold ui                       # terminal UI
gold web                      # the same UI in a browser at http://localhost:8000
gold import <module> <source> # run a single importer
gold check                    # check database integrity
gold journal                  # list journal entries
gold journal show 120-125     # show entries in detail
gold journal drop -1          # drop the last entry and rebuild
gold journal rename Expenses:Food Expenses:Groceries
gold journal rebuild          # replay the journal into a fresh database
```

Before replacing the database, `rebuild`, `drop` and `rename` check the new
one and stop if any check fails (use `--force` to replace it anyway). They keep
a backup of the data directory next to it, at `<data>.backup`.

### Keys in the UI

| Key                   | Action                                  |
| --------------------- | --------------------------------------- |
| `r`                   | Run all imports                         |
| `i`                   | Importer status                         |
| `b`                   | Balance unbalanced transactions         |
| `m`                   | Manage accounts                         |
| `a` / `e` / `c` / `d` | Add, edit, copy or delete a transaction |
| `/`                   | Search                                  |
| `Ctrl+D`              | Filter by date                          |
| `x`                   | Show or hide closed accounts            |
| `l`                   | Logs                                    |
| `q`                   | Quit                                    |

## Development

```sh
uv run pytest
uv run ruff check
```

The email parsing tests call the OpenRouter API and need
`OPENROUTER_API_KEY`. To skip them, add `--ignore=tests/importers/test_email.py`.

## License

[MIT](LICENSE)
