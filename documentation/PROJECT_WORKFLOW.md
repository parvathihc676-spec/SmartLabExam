# Project Workflow
1. Admin adds students and links RFID UID values to student USNs.
2. Admin creates the examination and assigns faculty.
3. Faculty starts the examination and sets inclusive program-number bounds.
4. Student taps RFID card. ESP32 sends the UID to Flask, which returns the linked USN/name.
5. OLED displays the identified student.
6. Student/faculty presses the physical allocation button.
7. ESP32 requests an allocation from Flask. Backend selects an unused number in the configured range and saves it.
8. ESP32 displays the returned program number; website reads the same database state and updates the student's row.
9. Faculty records marks and completes the exam as supported by the web interface.
