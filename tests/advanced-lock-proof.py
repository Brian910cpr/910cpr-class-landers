import psycopg as pg,os,threading,concurrent.futures as cf
if os.getenv('GITHUB_ACTIONS')!='true' or not __debug__: raise RuntimeError('Isolated CI only')
def conn():return pg.connect(host='127.0.0.1',port=55448,dbname='advanced_disposable',user='postgres',password='isolated-fixture-only',options='-c statement_timeout=3000')
with conn() as c:
 if not 170000<=c.info.server_version<180000 or c.info.dbname!='advanced_disposable': raise RuntimeError('Expected isolated PG17')
 c.execute('create table class_sessions(id int primary key);create table native_advanced_offer_cohort(session_id int primary key,starts_at int,instructor_id int,location_id int);create table seats(s int, qty int);insert into class_sessions select generate_series(1,12);insert into native_advanced_offer_cohort select id,(id-1)/4,1,1 from class_sessions')
def run(i):
 with conn() as c:
  barrier.wait(timeout=10)
  assert len(c.execute("""select cs.id from public.native_advanced_offer_cohort a
    join public.native_advanced_offer_cohort b on a.starts_at=b.starts_at and a.instructor_id=b.instructor_id and a.location_id=b.location_id
    join public.class_sessions cs on cs.id=b.session_id
    where a.session_id=%s order by cs.id for update of cs for share of a,b;""",(i,)).fetchall())==4
  start=(i-1)//4*4+1
  rows=c.execute('select s,sum(qty) from seats where s between %s and %s group by s',(start,start+3)).fetchall()
  if not rows or (rows[0][0]==i and rows[0][1]<4): c.execute('insert into seats values(%s,1)',(i,))
with cf.ThreadPoolExecutor(12) as pool:
 for j in range(10):
  with conn() as c:c.execute('truncate seats')
  for r in range(5):
   barrier=threading.Barrier(12)
   list(pool.map(run,range(1,13)))
  with conn() as c:
   result=c.execute('select (s-1)/4,count(distinct s),sum(qty) from seats group by 1 order by 1').fetchall()
   assert result==[(0,1,4),(1,1,4),(2,1,4)],result
print('600 synthetic attempts passed')