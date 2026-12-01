# Roomly — Hostel Room Exchange

Roomly provides an official, auditable workflow for hostel room exchanges:

- Students submit room preferences, subject to eligibility and block policy.
- Same-block staged transfers complete with one block-warden approval; cross-block transfers require source-block release followed by destination-block acceptance. Chief Wardens and Student Welfare Deans can review both stages.
- The matching engine finds direct exchanges and bounded rotation cycles.
- Every resident in a proposal must accept before an authorised warden reviews it.
- Students can review participant responses, optional decline explanations, and decision remarks; wardens can review their own decisions, while chief wardens and authorized oversight roles can review hostel-wide history.
- Approval updates all room allocations in one PostgreSQL transaction and creates a transfer record.
- Hostel administrators configure room inventory and exchange rules. Wardens review requests for their assigned blocks; Chief Wardens can review across blocks; Student Welfare Deans can review staged transfers and view analytics.

## Run locally

1. Create the local environment file and generate a local secret:

   ```powershell
   Copy-Item .env.example .env
   $key = python -c "import secrets; print(secrets.token_urlsafe(50))"
   (Get-Content .env -Raw).Replace('replace-with-a-unique-secret-key', $key) | Set-Content .env -NoNewline
   ```

2. Install dependencies and start Django:

   ```powershell
   python -m pip install -r requirements.txt
   python manage.py migrate
   python manage.py setup_roles
   python manage.py createsuperuser
   python manage.py runserver
   ```

   Visit <http://127.0.0.1:8000/>. Use the administrator portal at
   <http://127.0.0.1:8000/admin/>.

   Keep one hostname consistently: use either `localhost` or `127.0.0.1`.

3. In Admin, create hostel blocks and rooms, verify each room, assign student
   room allocations and eligibility, configure an active exchange policy, and
   assign wardens to their blocks. Add staff users to the appropriate role
   groups (`Wardens`, `Chief Wardens`, `Hostel Administrators`, or
   `Student Welfare Deans`).

4. To run reciprocal matching locally, start Redis on `localhost:6379` (for
   example, `docker run --rm --name roomly-redis -p 6379:6379 redis:7-alpine`),
   then run these commands in separate terminals:

   ```powershell
   celery -A config worker --loglevel=info --pool=solo
   celery -A config beat --loglevel=info
   ```

   Beat schedules matching once a minute and the worker processes it. Without
   both services, reciprocal requests remain open until a Chief Warden runs
   matching from the dashboard. Each matched student must accept the proposal
   from their Proposals page before it appears in the warden approval queue.
   Staged transfers do not use matching; their approvals are entered manually
   from the **Room transfer reviews** queue.

## Run tests

```powershell
python manage.py test
```

The PostgreSQL concurrency test uses separate threads and is skipped on
databases without `SELECT ... FOR UPDATE` support.

## Deploy to Render

The included [render.yaml](./render.yaml) provisions the Django web service,
PostgreSQL, Redis, a Celery worker, and Celery Beat. Beat checks request and
proposal expiry and runs bounded matching on a periodic schedule. Review
service and database pricing in Render before creating the Blueprint.

After deployment, create an administrator from the Render Shell:

```sh
python manage.py createsuperuser
```

Then configure inventory and permissions in Django Admin as described above.
Never commit `.env` or production credentials. Vercel is not a drop-in host for
this Django/Celery application; Render or another Python host is recommended.

## Transaction and locking strategy

Exchange approval uses one `transaction.atomic()` block. Every affected room is
locked first in ascending primary-key order, followed by resident allocations
and exchange requests in the same deterministic order. The service revalidates
eligibility, request state, and projected room capacity while those locks are
held, then updates every resident, marks the proposal complete, and writes the
transfer and audit records before commit. If any validation or database write
fails, the transaction rolls back every allocation change. PostgreSQL is
required for the row-locking and concurrency guarantees; SQLite is suitable
only for limited local checks, not production exchange approval.

Room occupancy currently uses this application's `StudentProfile` allocation
records. A live P03 integration requires that system's API or data contract;
none was included with the downloaded project.

## JSON API

The same workflow is available to authenticated clients using Django session
authentication and CSRF protection:

- `GET` / `POST` `/exchange-requests/`
- `GET` `/proposals/`
- `POST` `/proposals/<id>/respond/` with `{"decision":"accept"}` or `decline`
- `POST` `/proposals/<id>/approve/` with a decision and required remarks
- `GET` `/transfers/` and `/transfers/<uuid>/`

The web interface uses the same service layer and authorization checks as these
endpoints.
