# NL2SQL BI Copilot

A small web app for asking a PostgreSQL database questions in plain English. You connect a database, tick the tables the app may read, and type a question. A local model (Ollama) writes the SQL, the app checks it, and the result comes back as a chart or table.

I built it to learn how far you can trust model-written SQL, so most of the work went into the checking, not the chat.

## How it works

1. You connect a PostgreSQL database and choose which tables the model can see. Unticked tables are blocked, even if the model asks for them.
2. The backend gives the model only the ticked tables' structure and your question.
3. The SQL the model returns is parsed with `sqlglot` and rejected unless it is a single `SELECT` on ticked tables. Writes, multiple statements, system catalogs, unknown functions and bad joins are all refused. Results are capped at 500 rows.
4. Approved SQL runs in a read-only transaction with a 5 second timeout. If Postgres returns an error, the model gets the error and tries again, up to 2 times.
5. Every run is saved to an audit log. Results show as a bar, line, area or pie chart, or a table, with CSV export.

Simple questions such as "what tables do we have?" or "how are orders and products related?" are answered from the schema, with no model call.

Stack: FastAPI, Next.js, PostgreSQL, Ollama (`llama3.2:3b`).

## Setup

1. Create a database called `analytics_db`, run `db/init.sql`, then `python db/seed.py`. Set `ADMIN_DATABASE_URL` to your admin connection first. This creates a fake sales dataset to try the app on.
2. Install the model: `ollama pull llama3.2:3b`
3. Start the backend:
   ```bash
   cd backend
   python -m venv venv
   venv\Scripts\activate        # macOS/Linux: source venv/bin/activate
   pip install -r requirements.txt
   copy .env.example .env       # macOS/Linux: cp .env.example .env
   uvicorn app.main:app --reload --port 8000
   ```
   Then fill in `.env`. Connecting to a database on your own machine needs `ALLOW_PRIVATE_DB_HOSTS=true`, and the backend must be restarted after changing it.
4. Start the frontend:
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
5. Open http://localhost:3000.

Run the tests with `cd backend && python -m pytest tests`. They cover the SQL checker: valid queries, row limits and a list of attacks that must be rejected.

## Limitations

- **A query that runs is not always a correct answer.** The 3B model sometimes writes valid SQL that answers a different question. For example, a monthly revenue question can come back with no month column, so there is nothing to plot. Read the SQL shown under each result.
- **It is slow on a small machine.** On an 8 GB CPU-only laptop, one question takes roughly 20 to 200 seconds.
- **Accuracy has not been benchmarked.** I have not measured how often the answers are right.
- **The checker is not a substitute for database permissions.** Connect with a read-only role, since the checker is a second layer.
- **A ticked view can expose data from tables you did not tick.**
- **Table names with capital letters are not supported.**
- **There is no login.** Anyone who can open the page can add or remove data sources, so run it locally only.