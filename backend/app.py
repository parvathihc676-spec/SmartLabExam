from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, Response
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, os, csv, io, random, secrets
import re
from datetime import datetime
from backend.database import PostgresConnection, INTEGRITY_ERRORS

BASE_DIR=os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR=os.path.dirname(BASE_DIR)
FRONTEND_DIR=os.path.join(PROJECT_DIR,'frontend')
app=Flask(__name__, template_folder=os.path.join(FRONTEND_DIR,'templates'), static_folder=os.path.join(FRONTEND_DIR,'static'))
app.secret_key=os.environ.get('SMARTLAB_SECRET','change-this-secret-key')
DATA_DIR=os.path.join(BASE_DIR,'data')
# On deployment, point SMARTLAB_DATABASE at a file on the host's persistent disk
# (for example, /var/data/smartlab.db on Render). The bundled data directory is
# convenient locally, but is often ephemeral on cloud application instances.
DB=os.path.abspath(os.environ.get('SMARTLAB_DATABASE',os.path.join(DATA_DIR,'smartlab.db')))
os.makedirs(os.path.dirname(DB), exist_ok=True)
DATABASE_URL=os.environ.get('DATABASE_URL')
ALL_INTEGRITY_ERRORS=(sqlite3.IntegrityError,)+INTEGRITY_ERRORS
ALL_INPUT_ERRORS=(ValueError,)+ALL_INTEGRITY_ERRORS
def db():
 if DATABASE_URL: return PostgresConnection(DATABASE_URL)
 c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c
def init_db():
 with db() as c:
  schema='''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE,password TEXT,full_name TEXT,role TEXT);
  CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY,usn TEXT UNIQUE,name TEXT,department TEXT DEFAULT 'ISE',semester INTEGER DEFAULT 5,batch TEXT DEFAULT 'A',rfid_uid TEXT UNIQUE);
  CREATE TABLE IF NOT EXISTS exams(id INTEGER PRIMARY KEY,title TEXT,department TEXT,academic_year TEXT,semester INTEGER,batch TEXT,subject TEXT,exam_date TEXT,faculty_id INTEGER,student_usn_start TEXT,student_usn_end TEXT,program_start INTEGER DEFAULT 0,program_end INTEGER DEFAULT 0,status TEXT DEFAULT 'Ongoing',submitted_at TEXT);
  CREATE TABLE IF NOT EXISTS exam_students(id INTEGER PRIMARY KEY,exam_id INTEGER,usn TEXT,program_number INTEGER,viva INTEGER DEFAULT 0,writeup INTEGER DEFAULT 0,execution INTEGER DEFAULT 0,record_marks INTEGER DEFAULT 0,attendance TEXT DEFAULT 'Present',writeup_locked INTEGER DEFAULT 0,UNIQUE(exam_id,usn));
  CREATE TABLE IF NOT EXISTS cursors(exam_id INTEGER PRIMARY KEY,cursor_usn TEXT);
  CREATE TABLE IF NOT EXISTS hardware_active_exam(singleton INTEGER PRIMARY KEY CHECK(singleton=1),exam_id INTEGER);
  CREATE TABLE IF NOT EXISTS exam_programs(id INTEGER PRIMARY KEY,exam_id INTEGER NOT NULL,program_number INTEGER NOT NULL,question TEXT NOT NULL DEFAULT '',UNIQUE(exam_id,program_number));
  CREATE TABLE IF NOT EXISTS program_cycle_state(exam_id INTEGER PRIMARY KEY,cycle INTEGER DEFAULT 1);
  CREATE TABLE IF NOT EXISTS program_cycle_used(exam_id INTEGER,cycle INTEGER,program_number INTEGER,PRIMARY KEY(exam_id,cycle,program_number));
  CREATE TABLE IF NOT EXISTS program_cycle_order(exam_id INTEGER NOT NULL,cycle INTEGER NOT NULL,position INTEGER NOT NULL,program_number INTEGER NOT NULL,PRIMARY KEY(exam_id,cycle,position),UNIQUE(exam_id,cycle,program_number));
  CREATE TABLE IF NOT EXISTS program_cycle_state_v2(exam_id INTEGER PRIMARY KEY,cycle INTEGER NOT NULL DEFAULT 1,position INTEGER NOT NULL DEFAULT 0,last_program INTEGER);
  CREATE TABLE IF NOT EXISTS pending_reallocations(exam_id INTEGER,usn TEXT,old_program INTEGER,requested_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(exam_id,usn));'''
  if DATABASE_URL:
   schema=re.sub(r'\bid INTEGER PRIMARY KEY\b','id SERIAL PRIMARY KEY',schema)
  c.executescript(schema)
  if not c.execute('SELECT id FROM users WHERE username=?',('admin',)).fetchone(): c.execute('INSERT INTO users(username,password,full_name,role) VALUES(?,?,?,?)',('admin',generate_password_hash('admin123'),'Administrator','admin'))
  if not c.execute('SELECT id FROM users WHERE username=?',('faculty',)).fetchone(): c.execute('INSERT INTO users(username,password,full_name,role) VALUES(?,?,?,?)',('faculty',generate_password_hash('faculty123'),'Demo Faculty','faculty'))
init_db()
def login_required(): return bool(session.get('user_id'))
def role_required(role): return login_required() and session.get('role')==role
def exam_students(c,exam_id): return c.execute('SELECT es.*,s.name FROM exam_students es LEFT JOIN students s ON s.usn=es.usn WHERE exam_id=? ORDER BY usn',(exam_id,)).fetchall()
def get_cursor(c,eid):
 cur=c.execute('SELECT cursor_usn FROM cursors WHERE exam_id=?',(eid,)).fetchone()
 if cur: return cur['cursor_usn']
 first=c.execute('SELECT usn FROM exam_students WHERE exam_id=? ORDER BY usn LIMIT 1',(eid,)).fetchone()
 if not first: return None
 c.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)',(eid,first['usn']))
 return first['usn']
def set_cursor(c,eid,usn): c.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)',(eid,usn))
def next_unallocated_usn(c,eid,preferred=None):
 if preferred is None:
  row=c.execute('''SELECT usn FROM exam_students
   WHERE exam_id=? AND COALESCE(program_number,0)=0
   ORDER BY usn LIMIT 1''',(eid,)).fetchone()
 else:
  row=c.execute('''SELECT usn FROM exam_students
   WHERE exam_id=? AND COALESCE(program_number,0)=0
   ORDER BY CASE WHEN usn>=? THEN 0 ELSE 1 END, usn
   LIMIT 1''',(eid,preferred)).fetchone()
 return row['usn'] if row else None
def get_exam(c,eid): return c.execute('SELECT e.*,u.full_name faculty_name FROM exams e LEFT JOIN users u ON u.id=e.faculty_id WHERE e.id=?',(eid,)).fetchone()
def exam_program_options(c,eid):
 e=get_exam(c,eid)
 if not e or not e['program_start'] or e['program_end']<e['program_start']: return []
 configured=[r['program_number'] for r in c.execute('SELECT program_number FROM exam_programs WHERE exam_id=? ORDER BY program_number',(eid,)).fetchall()]
 # Admin owns the complete question bank (program numbers may be any positive integers).
 # Faculty range is the eligibility filter; never invent program numbers without questions.
 return [p for p in configured if e['program_start']<=p<=e['program_end']]
def program_question(c,eid,program):
 if program is None: return ''
 row=c.execute('SELECT question FROM exam_programs WHERE exam_id=? AND program_number=?',(eid,program)).fetchone()
 return row['question'] if row else ''
def fisher_yates_shuffle(items):
 # Fisher-Yates / Knuth shuffle using a cryptographically secure RNG.
 items=list(items)
 for i in range(len(items)-1, 0, -1):
  j=secrets.randbelow(i+1)
  items[i],items[j]=items[j],items[i]
 return items

def _load_or_create_cycle(c,eid,options,exclude_program=None):
 state=c.execute('SELECT cycle,position,last_program FROM program_cycle_state_v2 WHERE exam_id=?',(eid,)).fetchone()
 if state is None:
  cycle,position=1,0
  previous=c.execute('SELECT program_number FROM exam_students WHERE exam_id=? AND program_number IS NOT NULL ORDER BY id DESC LIMIT 1',(eid,)).fetchone()
  last_program=previous['program_number'] if previous else None
  c.execute('INSERT INTO program_cycle_state_v2(exam_id,cycle,position,last_program) VALUES(?,?,?,?)',(eid,cycle,position,last_program))
 else:
  cycle,position,last_program=int(state['cycle']),int(state['position']),state['last_program']

 order=c.execute('SELECT program_number FROM program_cycle_order WHERE exam_id=? AND cycle=? ORDER BY position',(eid,cycle)).fetchall()
 if not order:
  shuffled=fisher_yates_shuffle(options)
  # Prevent the first item of a new cycle matching the last allocation
  # of the previous cycle. Swapping preserves the shuffled set.
  if len(shuffled)>1 and last_program is not None and shuffled[0]==last_program:
   swap_index=1
   shuffled[0],shuffled[swap_index]=shuffled[swap_index],shuffled[0]
  c.executemany('INSERT INTO program_cycle_order(exam_id,cycle,position,program_number) VALUES(?,?,?,?)',[(eid,cycle,i,p) for i,p in enumerate(shuffled)])
  order=[{'program_number':p} for p in shuffled]
 return cycle,position,last_program,[int(r['program_number']) for r in order]

def _next_fisher_yates_program(c,eid,exclude_program=None):
 options=exam_program_options(c,eid)
 if not options:
  return None,'No eligible program questions exist in the selected range.'
 if len(options)==1 and exclude_program==options[0]:
  return None,'Cannot change to a different program because only one program is available.'

 # A skipped excluded program is consumed from the current shuffled cycle;
 # it is not assigned. This is used for faculty-requested reallocations.
 for _ in range(len(options)+1):
  cycle,position,last_program,sequence=_load_or_create_cycle(c,eid,options,exclude_program)
  if position>=len(sequence):
   cycle+=1
   position=0
   shuffled=fisher_yates_shuffle(options)
   if len(shuffled)>1 and last_program is not None and shuffled[0]==last_program:
    shuffled[0],shuffled[1]=shuffled[1],shuffled[0]
   c.execute('DELETE FROM program_cycle_order WHERE exam_id=? AND cycle=?',(eid,cycle))
   c.executemany('INSERT INTO program_cycle_order(exam_id,cycle,position,program_number) VALUES(?,?,?,?)',[(eid,cycle,i,p) for i,p in enumerate(shuffled)])
   sequence=shuffled
  prog=sequence[position]
  position+=1
  c.execute('UPDATE program_cycle_state_v2 SET cycle=?,position=? WHERE exam_id=?',(cycle,position,eid))
  if prog==exclude_program:
   continue
  c.execute('UPDATE program_cycle_state_v2 SET last_program=? WHERE exam_id=?',(prog,eid))
  return prog,None
 return None,'Unable to find an eligible program. Please try again.'

def random_unused(c,eid,exclude_program=None):
 # Kept for compatibility with any existing callers.
 prog,_err=_next_fisher_yates_program(c,eid,exclude_program)
 return prog

def assign_program(c,eid,usn,exclude_program=None):
 row=c.execute('SELECT program_number FROM exam_students WHERE exam_id=? AND usn=?',(eid,usn)).fetchone()
 if not row:
  return None,'Student was not found in this examination.'
 excluded=exclude_program if exclude_program is not None else row['program_number']
 prog,err=_next_fisher_yates_program(c,eid,excluded)
 if prog is None:
  return None,err
 c.execute('UPDATE exam_students SET program_number=?,writeup=0 WHERE exam_id=? AND usn=?',(prog,eid,usn))
 return prog,None
def next_cursor(c,eid,usn):
 row=c.execute('SELECT usn FROM exam_students WHERE exam_id=? AND usn>? ORDER BY usn LIMIT 1',(eid,usn)).fetchone()
 if row: return row['usn']
 first=c.execute('SELECT usn FROM exam_students WHERE exam_id=? ORDER BY usn LIMIT 1',(eid,)).fetchone()
 return first['usn'] if first else None

@app.route('/')
def index():
 if not login_required(): return redirect(url_for('login'))
 return redirect(url_for('admin_dashboard' if session['role']=='admin' else 'faculty_dashboard'))
@app.route('/login',methods=['GET','POST'])
def login():
 if request.method=='POST':
  role=request.form.get('role'); username=request.form.get('username','').strip(); pw=request.form.get('password','')
  with db() as c: u=c.execute('SELECT * FROM users WHERE username=? AND role=?',(username,role)).fetchone()
  if u and check_password_hash(u['password'],pw): session.update(user_id=u['id'],role=u['role'],full_name=u['full_name']); return redirect(url_for('index'))
  flash('Invalid login credentials.','error')
 return render_template('login.html')
@app.route('/logout')
def logout(): session.clear(); return redirect(url_for('login'))
@app.route('/admin')
def admin_dashboard():
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c:
  stats={'exams':c.execute('SELECT count(*) FROM exams').fetchone()[0],'faculty':c.execute("SELECT count(*) FROM users WHERE role='faculty'").fetchone()[0],'programs':c.execute('SELECT count(program_number) FROM exam_students').fetchone()[0],'students':c.execute('SELECT count(*) FROM students').fetchone()[0]}
  recent=c.execute('SELECT e.*,u.full_name faculty_name FROM exams e LEFT JOIN users u ON u.id=e.faculty_id ORDER BY e.id DESC LIMIT 5').fetchall()
 return render_template('admin_dashboard.html',stats=stats,recent=recent)
@app.route('/faculty')
def faculty_dashboard():
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  ongoing=c.execute('SELECT e.*,u.full_name faculty_name FROM exams e LEFT JOIN users u ON u.id=e.faculty_id WHERE e.faculty_id=? AND status="Ongoing" ORDER BY e.id DESC',(session['user_id'],)).fetchall()
  completed=c.execute('SELECT e.*,u.full_name faculty_name FROM exams e LEFT JOIN users u ON u.id=e.faculty_id WHERE e.faculty_id=? AND status="Completed" ORDER BY e.id DESC',(session['user_id'],)).fetchall()
 return render_template('faculty_dashboard.html',ongoing=ongoing,completed=completed)
@app.route('/exams')
def exams():
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: rows=c.execute('SELECT e.*,u.full_name faculty_name FROM exams e LEFT JOIN users u ON u.id=e.faculty_id ORDER BY e.id DESC').fetchall()
 return render_template('exams.html',exams=rows)
@app.route('/exams/create',methods=['GET','POST'])
def create_exam():
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: faculty=c.execute("SELECT * FROM users WHERE role='faculty' ORDER BY full_name").fetchall()
 if request.method=='POST':
  f=request.form; title=f.get('title','').strip(); subject=f.get('subject','').strip(); fac=f.get('faculty_id')
  if not title or not subject or not fac: flash('Complete required exam fields.','error'); return redirect(url_for('create_exam'))
  with db() as c:
   insert_exam='INSERT INTO exams(title,department,academic_year,semester,batch,subject,exam_date,faculty_id,student_usn_start,student_usn_end) VALUES(?,?,?,?,?,?,?,?,?,?)'
   if DATABASE_URL: insert_exam += ' RETURNING id'
   cur=c.execute(insert_exam,(title,f.get('department','ISE'),f.get('academic_year'),int(f.get('semester',5)),f.get('batch','A'),subject,f.get('exam_date'),int(fac),f.get('student_usn_start','').upper(),f.get('student_usn_end','').upper()))
   eid=cur.fetchone()['id'] if DATABASE_URL else cur.lastrowid
   names={}
   for line in f.get('manual_students','').splitlines():
    parts=[p.strip() for p in line.split(',',1)]
    if parts and parts[0]: names[parts[0].upper()]=parts[1] if len(parts)>1 else parts[0]
   start=f.get('student_usn_start','').strip().upper(); end=f.get('student_usn_end','').strip().upper()
   # Generate sequential numeric suffix if prefix and digit widths match
   if start and end and start[:-3]==end[:-3] and start[-3:].isdigit() and end[-3:].isdigit():
    a,b=int(start[-3:]),int(end[-3:]);
    for n in range(min(a,b),max(a,b)+1):
     usn=start[:-3]+str(n).zfill(3); c.execute('INSERT OR IGNORE INTO students(usn,name,department,semester,batch) VALUES(?,?,?,?,?)',(usn,names.get(usn,usn),f.get('department','ISE'),int(f.get('semester',5)),f.get('batch','A'))); c.execute('INSERT OR IGNORE INTO exam_students(exam_id,usn) VALUES(?,?)',(eid,usn))
   for usn,name in names.items():
    c.execute('INSERT OR IGNORE INTO students(usn,name,department,semester,batch) VALUES(?,?,?,?,?)',(usn,name,f.get('department','ISE'),int(f.get('semester',5)),f.get('batch','A'))); c.execute('INSERT OR IGNORE INTO exam_students(exam_id,usn) VALUES(?,?)',(eid,usn))
  flash('Examination created.','success'); return redirect(url_for('exams'))
 return render_template('create_exam.html',faculty=faculty)
@app.route('/admin/students',methods=['GET','POST'])
def students():
 if not role_required('admin'): return redirect(url_for('index'))
 if request.method=='POST':
  f=request.form; usn=f.get('usn','').strip().upper()
  if usn:
   with db() as c: c.execute('INSERT OR IGNORE INTO students(usn,name,department,semester,batch) VALUES(?,?,?,?,?)',(usn,f.get('name',''),f.get('department','ISE'),int(f.get('semester',5)),f.get('batch','A')))
   flash('Student added (duplicate USNs are ignored).','success')
  return redirect(url_for('students'))
 with db() as c: allstudents=c.execute('SELECT * FROM students ORDER BY usn').fetchall()
 return render_template('students.html',students=allstudents)
@app.route('/admin/students/import',methods=['POST'])
def import_students():
 if not role_required('admin'): return redirect(url_for('index'))
 file=request.files.get('student_file')
 if not file: flash('Choose a CSV file.','error'); return redirect(url_for('students'))
 try:
  rows=list(csv.DictReader(io.StringIO(file.stream.read().decode('utf-8-sig'))))
  with db() as c:
   for r in rows:
    usn=(r.get('USN') or r.get('usn') or '').strip().upper()
    if usn: c.execute('INSERT OR IGNORE INTO students(usn,name,department,semester,batch) VALUES(?,?,?,?,?)',(usn,r.get('Name') or r.get('name') or usn,r.get('Department') or 'ISE',int(r.get('Semester') or 5),r.get('Batch') or 'A'))
  flash(f'Imported {len(rows)} CSV row(s).','success')
 except Exception as ex: flash('CSV import failed: '+str(ex),'error')
 return redirect(url_for('students'))
@app.route('/admin/students/link-rfid',methods=['POST'])
def link_student_rfid_form():
 if not role_required('admin'): return redirect(url_for('index'))
 usn=request.form.get('usn','').strip().upper(); uid=request.form.get('uid','').replace(':','').replace(' ','').strip().upper()
 if not usn or not uid: flash('Enter both student USN and RFID UID.','error'); return redirect(url_for('students'))
 with db() as c:
  try:
   cur=c.execute('UPDATE students SET rfid_uid=? WHERE usn=?',(uid,usn))
   if cur.rowcount==0: flash('Student USN not found.','error')
   else: flash('RFID UID linked to '+usn+'.','success')
  except ALL_INTEGRITY_ERRORS: flash('This RFID UID is already linked to another student.','error')
 return redirect(url_for('students'))
@app.route('/admin/students/delete/<int:student_id>',methods=['POST'])
def delete_student(student_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: c.execute('DELETE FROM students WHERE id=?',(student_id,))
 flash('Student deleted.','success'); return redirect(url_for('students'))
@app.route('/admin/faculty',methods=['GET','POST'])
def manage_faculty():
 if not role_required('admin'): return redirect(url_for('index'))
 if request.method=='POST':
  f=request.form
  try:
   with db() as c: c.execute('INSERT INTO users(username,password,full_name,role) VALUES(?,?,?,?)',(f.get('username'),generate_password_hash(f.get('password')),f.get('full_name'),'faculty'))
   flash('Faculty account created.','success')
  except ALL_INTEGRITY_ERRORS: flash('Username already exists.','error')
  return redirect(url_for('manage_faculty'))
 with db() as c: faculty=c.execute("SELECT * FROM users WHERE role='faculty'").fetchall()
 return render_template('faculty_manage.html',faculty=faculty)
@app.route('/admin/faculty/reset/<int:user_id>',methods=['POST'])
def reset_faculty_password(user_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: c.execute('UPDATE users SET password=? WHERE id=? AND role="faculty"',(generate_password_hash(request.form.get('new_password')),user_id))
 flash('Password reset.','success'); return redirect(url_for('manage_faculty'))
@app.route('/admin/faculty/delete/<int:user_id>',methods=['POST'])
def delete_faculty(user_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: c.execute('DELETE FROM users WHERE id=? AND role="faculty" AND username != "faculty"',(user_id,))
 flash('Faculty deleted.','success'); return redirect(url_for('manage_faculty'))
@app.route('/exam/<int:exam_id>/start',methods=['POST'])
def start_exam(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if not e or e['faculty_id']!=session['user_id']:
   flash('You are not assigned to this examination.','error')
  elif e['status']!='Ongoing':
   flash('This examination is already completed and locked.','error')
  elif not e['program_start'] or e['program_end']<e['program_start']:
   flash('Set and save the program range before starting this examination.','error')
  elif not exam_program_options(c,exam_id):
   flash('No eligible programs found. Add program questions for this exam or configure its range.','error')
  else:
   first_waiting=next_unallocated_usn(c,exam_id,get_cursor(c,exam_id))
   if first_waiting: set_cursor(c,exam_id,first_waiting)
   c.execute('INSERT OR REPLACE INTO hardware_active_exam(singleton,exam_id) VALUES(1,?)',(exam_id,))
   flash(f'{e["title"]} started and activated for the ESP32. The device will detect it automatically.','success')
 return redirect(url_for('faculty_exam',exam_id=exam_id))
@app.route('/exam/<int:exam_id>')
def faculty_exam(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if not e or e['faculty_id']!=session['user_id']: return redirect(url_for('faculty_dashboard'))
  rows=exam_students(c,exam_id); cur=get_cursor(c,exam_id); cursor_student=next((s for s in rows if s['usn']==cur),None); rows=[dict(s,program_question=program_question(c,exam_id,s['program_number'])) for s in rows]
 return render_template('exam_workspace.html',exam=e,students=rows,cursor_student=cursor_student,cursor_usn=cur)
@app.route('/exam/<int:exam_id>/program-range',methods=['POST'])
def set_program_range(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if e and e['faculty_id']==session['user_id'] and e['status']=='Ongoing':
   try: start=int(request.form.get('program_start',0)); end=int(request.form.get('program_end',0))
   except (ValueError,TypeError): start=0; end=0
   if start>=1 and end>=start:
    c.execute('UPDATE exams SET program_start=?,program_end=? WHERE id=?',(start,end,exam_id))
    c.execute('DELETE FROM program_cycle_used WHERE exam_id=?',(exam_id,))
    c.execute('DELETE FROM program_cycle_order WHERE exam_id=?',(exam_id,))
    c.execute('DELETE FROM program_cycle_state_v2 WHERE exam_id=?',(exam_id,))
    c.execute('INSERT OR REPLACE INTO program_cycle_state(exam_id,cycle) VALUES(?,1)',(exam_id,))
    in_range=c.execute('SELECT COUNT(*) FROM exam_programs WHERE exam_id=? AND program_number BETWEEN ? AND ?',(exam_id,start,end)).fetchone()[0]
    if in_range: flash(f'Range P{start}–P{end} saved. {in_range} program question(s) are eligible.','success')
    else: flash(f'Range P{start}–P{end} saved, but no admin-added program questions are inside this range yet. Add questions in Admin → Manage Programs & Questions.','warning')
   else: flash('Invalid program range. Ending number must be greater than or equal to starting number.','error')
 return redirect(url_for('faculty_exam',exam_id=exam_id))
@app.route('/exam/<int:exam_id>/cursor',methods=['POST'])
def cursor_route(exam_id):
 if not role_required('faculty'): return jsonify(error='unauthorized'),401
 action=request.form.get('action'); usn=request.form.get('usn')
 with db() as c:
  e=get_exam(c,exam_id)
  if not e or e['faculty_id']!=session['user_id']: return jsonify(error='forbidden'),403
  rows=exam_students(c,exam_id); usns=[r['usn'] for r in rows]; current=get_cursor(c,exam_id)
  if action=='set' and usn in usns: current=usn
  elif action in ('next','prev') and usns:
   ix=usns.index(current) if current in usns else 0; current=usns[(ix+(1 if action=='next' else -1))%len(usns)]
  if current: set_cursor(c,exam_id,current)
 return jsonify(cursor_usn=current)
@app.route('/exam/<int:exam_id>/state')
def exam_state(exam_id):
 if not role_required('faculty'): return jsonify(error='unauthorized'),401
 with db() as c:
  e=get_exam(c,exam_id)
  if not e or e['faculty_id']!=session['user_id']: return jsonify(error='forbidden'),403
  rows=exam_students(c,exam_id); programs={r['usn']:r['program_number'] for r in rows}
  program_numbers=sorted({int(p) for p in programs.values() if p})
  questions={}
  if program_numbers:
   placeholders=','.join('?' for _ in program_numbers)
   question_rows=c.execute(f'SELECT program_number,question FROM exam_programs WHERE exam_id=? AND program_number IN ({placeholders})',(exam_id,*program_numbers)).fetchall()
   questions={str(r['program_number']):r['question'] for r in question_rows}
  cur=get_cursor(c,exam_id)
 return jsonify(programs=programs,questions=questions,cursor_usn=cur)
@app.route('/exam/<int:exam_id>/marks',methods=['POST'])
def save_marks(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 f=request.form; usn=f.get('student_usn')
 with db() as c:
  e=get_exam(c,exam_id)
  if e and e['faculty_id']==session['user_id'] and e['status']=='Ongoing':
   att=f.get('attendance','Present')
   v=0 if att=='Absent' else max(0,min(15,int(f.get('viva',0))))
   w=0 if att=='Absent' else max(0,min(10,int(f.get('writeup',0))))
   lockrow=c.execute('SELECT writeup_locked FROM exam_students WHERE exam_id=? AND usn=?',(exam_id,usn)).fetchone()
   if lockrow and lockrow['writeup_locked']: w=0
   ex=0 if att=='Absent' else max(0,min(15,int(f.get('execution',0))))
   rec=0 if att=='Absent' else max(0,min(10,int(f.get('record_marks',0))))
   c.execute('UPDATE exam_students SET viva=?,writeup=?,execution=?,record_marks=?,attendance=? WHERE exam_id=? AND usn=?',(v,w,ex,rec,att,exam_id,usn))
   if att=='Absent': nxt=next_cursor(c,exam_id,usn); set_cursor(c,exam_id,nxt) if nxt else None
 flash('Marks saved.','success'); return redirect(url_for('faculty_exam',exam_id=exam_id)+'#row-'+usn)
@app.route('/exam/<int:exam_id>/change-program',methods=['POST'])
def change_program(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 usn=(request.form.get('student_usn') or '').strip().upper()
 message='Unable to request program change.'; category='error'
 with db() as c:
  e=get_exam(c,exam_id)
  student=c.execute('SELECT program_number FROM exam_students WHERE exam_id=? AND usn=?',(exam_id,usn)).fetchone() if usn else None
  if e and e['faculty_id']==session['user_id'] and e['status']=='Ongoing' and student and student['program_number'] is not None:
   old_program=student['program_number']
   c.execute('INSERT OR REPLACE INTO pending_reallocations(exam_id,usn,old_program) VALUES(?,?,?)',(exam_id,usn,old_program))
   c.execute('UPDATE exam_students SET program_number=NULL,writeup=0,writeup_locked=1 WHERE exam_id=? AND usn=?',(exam_id,usn))
   message=f'{usn}: Program P{old_program} cancelled. Waiting for hardware allocation.'; category='success'
  elif not e: message='Exam not found.'
  elif e['faculty_id']!=session['user_id']: message='You are not assigned to this examination.'
  elif e['status']!='Ongoing': message='Change Program is available only while the exam is ongoing.'
  elif not student: message='Student record not found in this exam.'
  else: message='Student has no allocated program to change.'
 flash(message,category)
 return redirect(url_for('faculty_exam',exam_id=exam_id)+'#row-'+usn)
@app.route('/exam/<int:exam_id>/submit',methods=['POST'])
def submit_exam(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if e and e['faculty_id']==session['user_id'] and e['status']=='Ongoing':
   c.execute('UPDATE exams SET status="Completed",submitted_at=? WHERE id=?',(datetime.now().strftime('%Y-%m-%d %H:%M'),exam_id)); c.execute('DELETE FROM hardware_active_exam WHERE singleton=1 AND exam_id=?',(exam_id,))
 flash('Examination submitted and locked.','success'); return redirect(url_for('faculty_dashboard'))
@app.route('/exam/<int:exam_id>/report')
def exam_report(exam_id):
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if not e or e['faculty_id']!=session['user_id']: return redirect(url_for('faculty_dashboard'))
  rows=exam_students(c,exam_id)
 out=io.StringIO(); w=csv.writer(out); w.writerow(['Exam','USN','Student','Program','Writeup','Execution','Viva','Record','Total / 50'])
 for r in rows: total=(r['writeup'] or 0)+(r['execution'] or 0)+(r['viva'] or 0)+(r['record_marks'] or 0); w.writerow([e['title'],r['usn'],r['name'],r['program_number'],r['writeup'],r['execution'],r['viva'],r['record_marks'],total])
 return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment;filename=exam_{exam_id}_report.csv'})
@app.route('/results')
def results():
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c: rows=c.execute('SELECT e.title,es.usn,s.name,es.program_number,es.writeup,es.execution,es.viva,es.record_marks,(es.writeup+es.execution+es.viva+es.record_marks) total FROM exam_students es JOIN exams e ON e.id=es.exam_id LEFT JOIN students s ON s.usn=es.usn WHERE e.faculty_id=? AND e.status="Completed" ORDER BY e.id DESC,es.usn',(session['user_id'],)).fetchall()
 return render_template('results.html',rows=rows)
@app.route('/results/export')
def export_results():
 if not role_required('faculty'): return redirect(url_for('index'))
 with db() as c: rows=c.execute('SELECT e.title,es.usn,s.name,es.program_number,es.writeup,es.execution,es.viva,es.record_marks,(es.writeup+es.execution+es.viva+es.record_marks) total FROM exam_students es JOIN exams e ON e.id=es.exam_id LEFT JOIN students s ON s.usn=es.usn WHERE e.faculty_id=? AND e.status="Completed"',(session['user_id'],)).fetchall()
 out=io.StringIO(); w=csv.writer(out); w.writerow(['Exam','USN','Student','Program','Write-up','Execution','Viva','Record','Total']); w.writerows([tuple(r) for r in rows]); return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment;filename=results.csv'})
@app.route('/admin/exam/<int:exam_id>/programs',methods=['GET','POST'])
def manage_exam_programs(exam_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c:
  e=get_exam(c,exam_id)
  if not e: return redirect(url_for('exams'))
  if request.method=='POST':
   try:
    pn=int(request.form.get('program_number','0')); question=request.form.get('question','').strip(); edit_id=request.form.get('program_id','').strip()
    if pn<1 or not question: flash('Enter a valid program number and its question.','error')
    else:
     if edit_id: c.execute('UPDATE exam_programs SET program_number=?,question=? WHERE id=? AND exam_id=?',(pn,question,int(edit_id),exam_id))
     else: c.execute('INSERT INTO exam_programs(exam_id,program_number,question) VALUES(?,?,?) ON CONFLICT(exam_id,program_number) DO UPDATE SET question=excluded.question',(exam_id,pn,question))
     c.execute('DELETE FROM program_cycle_used WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_order WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_state_v2 WHERE exam_id=?',(exam_id,)); c.execute('INSERT OR REPLACE INTO program_cycle_state(exam_id,cycle) VALUES(?,1)',(exam_id,))
     flash(f'Program P{pn} saved for {e["title"]}.','success')
   except ALL_INPUT_ERRORS: flash('Invalid program number.','error')
   return redirect(url_for('manage_exam_programs',exam_id=exam_id))
  programs=c.execute('SELECT * FROM exam_programs WHERE exam_id=? ORDER BY program_number',(exam_id,)).fetchall()
  edit_id=request.args.get('edit',type=int); edit_program=c.execute('SELECT * FROM exam_programs WHERE exam_id=? AND id=?',(exam_id,edit_id)).fetchone() if edit_id else None
 return render_template('manage_exam_programs.html',exam=e,programs=programs,edit_program=edit_program)
@app.route('/admin/exam/<int:exam_id>/programs/delete/<int:program_id>',methods=['POST'])
def delete_exam_program(exam_id,program_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c:
  c.execute('DELETE FROM exam_programs WHERE id=? AND exam_id=?',(program_id,exam_id)); c.execute('DELETE FROM program_cycle_used WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_order WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_state_v2 WHERE exam_id=?',(exam_id,)); c.execute('INSERT OR REPLACE INTO program_cycle_state(exam_id,cycle) VALUES(?,1)',(exam_id,))
 flash('Program question deleted from this exam.','success')
 return redirect(url_for('manage_exam_programs',exam_id=exam_id))
@app.route('/exam/<int:exam_id>/delete',methods=['POST'])
def delete_exam(exam_id):
 if not role_required('admin'): return redirect(url_for('index'))
 with db() as c: c.execute('DELETE FROM exam_students WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM cursors WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM exam_programs WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_used WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_order WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_state_v2 WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM program_cycle_state WHERE exam_id=?',(exam_id,)); c.execute('DELETE FROM exams WHERE id=?',(exam_id,))
 flash('Exam deleted.','success'); return redirect(url_for('exams'))
@app.route('/change-password',methods=['GET','POST'])
def change_password():
 if not login_required(): return redirect(url_for('login'))
 if request.method=='POST':
  with db() as c: u=c.execute('SELECT * FROM users WHERE id=?',(session['user_id'],)).fetchone()
  f=request.form
  if not check_password_hash(u['password'],f.get('current_password','')): flash('Current password incorrect.','error')
  elif f.get('new_password')!=f.get('confirm_password') or len(f.get('new_password',''))<6: flash('New password confirmation does not match or is too short.','error')
  else:
   with db() as c: c.execute('UPDATE users SET password=? WHERE id=?',(generate_password_hash(f.get('new_password')),session['user_id']))
   flash('Password updated.','success'); return redirect(url_for('index'))
 return render_template('change_password.html')
# ESP32 API: report the examination currently activated by faculty
@app.route('/api/hardware/active-exam',methods=['GET'])
def hardware_active_exam():
 with db() as c:
  row=c.execute('SELECT exam_id FROM hardware_active_exam WHERE singleton=1').fetchone()
  if not row: return jsonify(active=False)
  e=get_exam(c,int(row['exam_id']))
  if not e or e['status']!='Ongoing' or not e['program_start'] or e['program_end']<e['program_start']:
   c.execute('DELETE FROM hardware_active_exam WHERE singleton=1')
   return jsonify(active=False)
 return jsonify(active=True,exam_id=e['id'],exam_name=e['title'])

# ESP32 API: identify card UID to student USN/name
@app.route('/api/hardware/identify',methods=['POST'])
def hardware_identify():
 data=request.get_json(silent=True) or {}; uid=str(data.get('uid','')).replace(':','').replace(' ','').upper()
 with db() as c: s=c.execute('SELECT usn,name FROM students WHERE upper(replace(rfid_uid,":",""))=?',(uid,)).fetchone()
 if not s: return jsonify(success=False,error='RFID UID not linked to a student',uid=uid),404
 return jsonify(success=True,uid=uid,usn=s['usn'],name=s['name'])
# Admin utility to associate scanned UID with student (call from a protected admin tool or trusted local request)
@app.route('/api/admin/link-rfid',methods=['POST'])
def link_rfid():
 if not role_required('admin'): return jsonify(success=False,error='admin login required'),401
 data=request.get_json(silent=True) or {}; usn=str(data.get('usn','')).upper(); uid=str(data.get('uid','')).replace(':','').replace(' ','').upper()
 if not usn or not uid: return jsonify(success=False,error='usn and uid required'),400
 with db() as c:
  try: c.execute('UPDATE students SET rfid_uid=? WHERE usn=?',(uid,usn))
  except ALL_INTEGRITY_ERRORS: return jsonify(success=False,error='UID already linked'),409
 return jsonify(success=True,usn=usn,uid=uid)
# ESP32 button request: exam_id and optionally USN. If no USN, cursor USN is allocated.
@app.route('/api/hardware/allocate',methods=['POST'])
def hardware_allocate():
 data=request.get_json(silent=True) or {}; eid=data.get('exam_id'); usn=str(data.get('usn','')).upper().strip()
 if not eid: return jsonify(success=False,error='exam_id is required'),400
 with db() as c:
  active=c.execute('SELECT exam_id FROM hardware_active_exam WHERE singleton=1').fetchone()
  if not active or int(active['exam_id'])!=int(eid): return jsonify(success=False,error='This is not the currently active hardware examination'),409
  e=get_exam(c,int(eid))
  if not e: return jsonify(success=False,error='Exam not found'),404
  if e['status']!='Ongoing': return jsonify(success=False,error='Exam is locked/completed'),409
  if not e['program_start'] or e['program_end']<e['program_start']: return jsonify(success=False,error='Faculty has not configured program range'),409
  cursor=get_cursor(c,int(eid))
  pending=None
  # Physical button without RFID prioritizes the oldest pending change request.
  if not usn:
   pending=c.execute('SELECT usn,old_program FROM pending_reallocations WHERE exam_id=? ORDER BY requested_at LIMIT 1',(eid,)).fetchone()
  if pending:
   target=pending['usn']; previous=pending['old_program']; is_reallocation=True
  else:
   target=usn or next_unallocated_usn(c,int(eid),cursor); previous=None; is_reallocation=False
  if not target: return jsonify(success=False,error='All students in this examination already have programs allocated.'),409
  existing=c.execute('SELECT program_number FROM exam_students WHERE exam_id=? AND usn=?',(eid,target)).fetchone()
  if not existing: return jsonify(success=False,error='USN not part of this examination'),404
  # If the RFID USN itself has a pending change, treat it as a reallocation too.
  if not pending and usn:
   pending=c.execute('SELECT old_program FROM pending_reallocations WHERE exam_id=? AND usn=?',(eid,target,)).fetchone()
   if pending: previous=pending['old_program']; is_reallocation=True
  if existing['program_number'] is not None and not is_reallocation:
   nxt=next_unallocated_usn(c,int(eid),next_cursor(c,int(eid),target)) if not usn else next_unallocated_usn(c,int(eid),cursor)
   if nxt: set_cursor(c,int(eid),nxt)
   return jsonify(success=True,exam_id=int(eid),usn=target,program=existing['program_number'],already_allocated=True,is_reallocation=False,cursor_usn=nxt,question=program_question(c,int(eid),existing['program_number']))
  prog,err=assign_program(c,int(eid),target,exclude_program=previous)
  if prog is None: return jsonify(success=False,error=err),409
  if is_reallocation:
   c.execute('DELETE FROM pending_reallocations WHERE exam_id=? AND usn=?',(eid,target))
  nxt=next_unallocated_usn(c,int(eid),next_cursor(c,int(eid),target)); set_cursor(c,int(eid),nxt) if nxt else None
  return jsonify(success=True,exam_id=int(eid),usn=target,program=prog,is_reallocation=is_reallocation,question=program_question(c,int(eid),prog),cursor_usn=nxt)
if __name__=='__main__': app.run(host='0.0.0.0',port=5000,debug=False)
