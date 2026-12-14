import sys, importlib.util
spec=importlib.util.spec_from_file_location("tracker",__import__("pathlib").Path(__file__).resolve().parents[1] / "custom_components/home_tools/modules/vacuum/tracker.py")
t=importlib.util.module_from_spec(spec); sys.modules['tracker']=t; spec.loader.exec_module(t)
from datetime import datetime, timezone
def test_run():
    tr=t.RunTracker("vacuum.wz",True,120)
    tr.state_changed("docked",0); tr.room_changed("wohnzimmer",0); tr.mode_changed("vac_and_mop",0)
    tr.set_job({"kinderzimmer_2","flur","bad"})
    tr.state_changed("cleaning",10)
    tr.room_changed("kinderzimmer_2",100)      # 90 s WZ (zu kurz)
    tr.room_changed("flur",700)                # 600 s Vici
    tr.mode_changed("vacuum",800)              # Flur 100 s b
    tr.state_changed("returning",1000)         # Flur 300 s gesamt (b)
    tr.room_changed("wohnzimmer",1050)
    r=tr.state_changed("docked",1100)
    assert r.status==t.RESULT_PARTIAL, r.status
    areas={x.area:x for x in r.records}
    assert set(areas)=={"kinderzimmer_2","flur"}
    assert areas["flur"].kind==t.KIND_BOTH and areas["kinderzimmer_2"].kind==t.KIND_BOTH
    assert r.missing==["bad"]
def test_error_and_nomop():
    tr=t.RunTracker("vacuum.ab",False,60); tr.room_changed("kuche",0); tr.mode_changed("vac_and_mop",0)
    tr.state_changed("cleaning",0); tr.state_changed("error",300); r=tr.state_changed("docked",400)
    assert r.status==t.RESULT_ERROR and r.records[0].kind=="v" and not r.records[0].success
def test_match():
    areas={"kinderzimmer_2":"Victoria","kinderzimmer":"Robin","kuche":"Küche","arbeitszimmer":"Arbeitsschrank","wohnzimmer":"Wohnzimmer"}
    assert t.match_area("Küche",areas)=="kuche"
    assert t.match_area("kitchen",areas,{"Kitchen":"kuche"})=="kuche"
    assert t.match_area("Robins Zimmer",areas)=="kinderzimmer"
    assert t.match_area("Wohnzimmer groß",areas)=="wohnzimmer"
    assert t.match_area("Garage",areas) is None
def test_daymap():
    now=datetime(2026,12,7,12,tzinfo=timezone.utc)
    recs=[t.CleanRecord("flur",now.timestamp()-86400,300,"v","x",True),t.CleanRecord("flur",now.timestamp()-86000,300,"m","x",True),t.CleanRecord("flur",now.timestamp()-20*86400,300,"v","x",True)]
    assert t.day_map(recs,10,now)=={"2026-12-06":"b"}
    assert t.last_time(recs,{"m","b"}) is not None


def test_day_runs():
    CleanRecord, day_runs = t.CleanRecord, t.day_runs
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    ts = now.timestamp()
    recs = [CleanRecord("flur", ts - 3600, 600, "v", "r", True),
            CleanRecord("flur", ts - 7200, 600, "m", "r", True),
            CleanRecord("flur", ts - 5000, 600, "v", "r", False),
            CleanRecord("flur", ts - 86400 * 2, 600, "b", "r", True)]
    out = day_runs(recs, 10, now)
    assert out["2026-12-07"] == ["m", "v"]
    assert out["2026-12-05"] == ["b"]


def test_progress_gleitend():
    tr = t.RunTracker("vacuum.x", True, 60)
    tr.set_job({"flur", "kuche"})
    tr.state_changed("cleaning", 0)
    tr.room_changed("flur", 0)
    exp = {"flur": 600, "kuche": 600}
    assert tr.progress(exp, 300) == 25          # Flur halb fertig, Küche offen
    tr.room_changed("kuche", 600)                # Flur verlassen -> voll
    assert tr.progress(exp, 600) == 50
    assert tr.progress(exp, 6000) == 98          # Küche max. 95 % bis zum Verlassen


def test_expected_durations():
    R = t.CleanRecord
    recs = {"flur": [R("flur", 1, 300, "v", "r", True), R("flur", 2, 500, "v", "r", True), R("flur", 3, 900, "v", "other", True)]}
    assert t.expected_durations(recs, "r") == {"flur": 400}


def test_aktueller_raum_noch_nicht_fertig():
    tr = t.RunTracker("vacuum.x", True, 60)
    tr.set_job({"kuche"})
    tr.state_changed("cleaning", 0)
    tr.room_changed("kuche", 0)
    assert tr.cleaned_so_far == []                 # noch im Raum
    assert tr.progress({"kuche": 600}, 1200) == 95
    tr.state_changed("returning", 1300)
    assert tr.cleaned_so_far == ["kuche"]
    assert tr.progress({"kuche": 600}, 1300) == 100


def test_room_progress_und_restzeit():
    tr = t.RunTracker("vacuum.x", True, 60)
    tr.set_job({"flur", "kuche"})
    tr.state_changed("cleaning", 0)
    tr.room_changed("flur", 0)
    tr.room_changed("kuche", 600)
    exp = {"flur": 600, "kuche": 600}
    assert tr.room_progress(exp, 900) == {"flur": 100, "kuche": 50}
    assert tr.remaining_minutes(exp, 900) == 5


def test_auftrag_von_aussen_besuchte_raeume():
    tr = t.RunTracker("vacuum.x", True, 60)
    tr.room_changed("kuche", 0)
    tr.state_changed("cleaning", 0)
    assert tr.current_job == ["kuche"]
    tr.room_changed("flur", 300)
    assert tr.current_job == ["flur", "kuche"]
    tr.set_job({"kuche"})                      # nachträglich bekannter Auftrag ersetzt die Schätzung
    assert tr.current_job == ["kuche"]


def test_day_runs_hoechstens_einmal_pro_stunde():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 7, 20, tzinfo=timezone.utc)
    ts = now.timestamp()
    R = t.CleanRecord
    recs = [R("wz", ts - 7200, 600, "v", "r", True),
            R("wz", ts - 5400, 600, "m", "r", True),   # 30 min später -> zählt nicht extra
            R("wz", ts - 600, 600, "v", "r", True)]    # > 1 h später -> zweite Reinigung
    assert t.day_runs(recs, 10, now)["2026-12-07"] == ["b", "v"]
