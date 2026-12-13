# SmartLabExam — Integrated Mini Project (Frontend + Backend + Hardware)

This is the integrated project folder. The original website templates and static frontend assets are retained and served by Flask. Flask backend/database code is in `backend/`; ESP32 firmware is in `hardware/ESP32/`.

## Quick start (Windows)
1. Extract this folder.
2. Open it in VS Code.
3. Run `run.bat`, or manually:
   ```bat
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r backend\requirements.txt
   python run.py
   ```
4. Open **http://127.0.0.1:5000**.

## Demo accounts
- Admin: `admin` / `admin123`
- Faculty: `faculty` / `faculty123`

Change demo passwords before any real use. This is a local classroom prototype.


## Setup sequence
1. Admin login and add students (or CSV import).
2. Add faculty if needed and create an examination, assigning a faculty account.
3. In Arduino IDE open `hardware/ESP32/SmartLabExam_ESP32.ino` and install libraries: MFRC522, Adafruit SSD1306, Adafruit GFX, ArduinoJson.
4. Configure `WIFI_SSID`, `WIFI_PASSWORD`, and `SERVER_BASE` (laptop IPv4, not `localhost`) in the sketch. Exam ID is fetched automatically; do not hardcode it.
5. Laptop and ESP32 must be on the same Wi-Fi/hotspot; ESP32 requires 2.4 GHz. Windows Firewall may need to allow Python on private networks. Replace the placeholder Wi-Fi values in the sketch before uploading.
6. Upload the sketch. Scan a card. Copy the UID from Serial Monitor (115200 baud) and link it to the matching student from Admin > Manage Students.
7. Admin opens Examinations → Manage Programs & Questions for the specific exam and adds each program number with its full question. Faculty opens My Examinations → Join Exam, sets the inclusive program range, saves it, then clicks Start Exam & Connect Hardware.
8. Scan a linked RFID card or press the physical button without a card to allocate to the next unallocated USN. The large OLED program popup appears for 15 seconds. OLED and faculty page should show the same allocation.

## Hardware pins
- MFRC522: SS/SDA GPIO5, SCK GPIO18, MOSI GPIO23, MISO GPIO19, RST GPIO4, 3.3V, GND.
- SSD1306 OLED: SDA GPIO21, SCL GPIO22, 3.3V, GND.
- Button: GPIO27 to GND. Firmware uses `INPUT_PULLUP`.

## Folder map
- `frontend/templates/`: HTML/Jinja pages
- `frontend/static/`: CSS, JavaScript, CSV template
- `backend/app.py`: Flask routes and API
- `backend/data/`: SQLite DB created at runtime
- `hardware/ESP32/`: ESP32 sketch
- `documentation/`: setup and flow references

## Notes
- CSV import is supported; Excel import is not implemented in this starter.
- Backend allocation is shared by the physical device and web interface. Allocation requires an exam to be ongoing and a program range to be configured.
- Default secret and demo credentials are for testing only. Do not expose this app to the public internet.

## Dynamic hardware exam selection

The ESP32 firmware does not contain a fixed Exam ID. When faculty opens an exam workspace using Start Exam, the backend marks it as the active hardware examination. The ESP32 polls `GET /api/hardware/active-exam` every five seconds and uses the returned ID for program allocation. Submitting the examination deactivates it. Hardware allocation requests are rejected unless they target the currently active examination.

Update the ESP32 `SERVER_BASE` if the laptop's Wi-Fi IPv4 address changes. Laptop and ESP32 must be on a network that permits local-device communication.

## Deployment database persistence

The default SQLite database is `backend/data/smartlab.db`, which is suitable for local use. Many cloud hosts use temporary instance storage, so this database can be reset when an instance restarts or a new deployment is released. To retain data, attach a persistent disk/volume in your hosting provider and set the environment variable `SMARTLAB_DATABASE` to the full path of a SQLite file on that mounted volume (for example, `/var/data/smartlab.db` when the volume is mounted at `/var/data`). The app creates the database and its parent directory if needed. Keep the mount path and environment variable stable across deployments. Do not point SQLite at a read-only directory or a shared network filesystem.

If data has already disappeared after a restart, the old database may not be recoverable from the host. If the host still has the old database file, copy it to the persistent volume before switching the app to that path.

### Render setup

For Render, use build command `pip install -r backend/requirements.txt` and start command `gunicorn run:app`. Add a persistent disk to the web service with mount path `/var/data`, then add the environment variable `SMARTLAB_DATABASE=/var/data/smartlab.db`. Render's filesystem outside the mounted disk is ephemeral; persistent disks require a paid web service and support one service instance. If the service currently has data in its old ephemeral `backend/data/smartlab.db`, copy that file to `/var/data/smartlab.db` before switching over if it is still accessible.

### Free Render + PostgreSQL setup

For a no-cost hobby deployment, keep the Flask app on Render's Free web service and store its database in a separate PostgreSQL service. Render Free web services lose local files and can sleep while idle. Render Free Postgres expires 30 days after creation, so use an external provider whose free database plan has persistent storage, such as Neon. Create a PostgreSQL project there and copy its pooled connection URL into the Render service's `DATABASE_URL` environment variable. Keep this URL private. The app then creates its tables in PostgreSQL when it starts. Neon Free currently includes 1 GB per project and 100 CU-hours per month; compute pauses after five idle minutes. Free plans do not guarantee that data can never be lost, so export a backup regularly and keep it somewhere separate from the app and database.

Build command: `pip install -r backend/requirements.txt`

Start command: `gunicorn run:app`

## Updated exam-specific program questions
- Admin: Examinations → **Manage Programs & Questions** for an exam. Add/edit/delete program numbers and their full question text.
- Program question lists are exam-specific and are not shared across examinations.
- Faculty: **Join Exam** opens the workspace. Use **Start Exam & Connect Hardware** inside the workspace to activate the exam on the ESP32.
- Allocation selects program numbers within the faculty-set range. If that exam has configured questions, only configured program numbers inside that range are eligible. Allocation cycles reshuffle and can repeat after a full cycle.
- ESP32 physical button can allocate to an RFID-identified student, or when no RFID student is identified, allocate to the next USN cursor student. It polls the server for active exam changes and reconnects without re-uploading firmware.

## Allocation and reallocation behavior

- Program questions are stored per exam, not in a global program bank.
- Program selection is limited to the faculty saved range; when exam-specific questions exist, only question numbers within that range are eligible.
- Program number cycle tracking is separate per exam and resets when the exam program catalog or range changes. The program list shuffles/cycles so a 12-program pool can serve a larger class (e.g. 30 students).
- Direct physical-button allocation skips USNs that already have programs and moves the cursor to the next unallocated student. When every student has an allocation, the API returns a clear completed-allocation response instead of getting stuck on an already assigned USN.
- Change Program assigns a replacement program from the exam's eligible pool and resets that student's Write-up mark to zero.
- The ESP32 reconnects Wi-Fi and polls the active exam from Flask; changing the active exam from the workspace is detected without re-uploading the sketch.
