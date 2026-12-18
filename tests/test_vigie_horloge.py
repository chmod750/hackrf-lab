"""Vigie, horloge 4G : signal trop faible, deux mesures qui ne concordent pas, historique instable, profil."""
from hackrf_lab import vigie
from hackrf_lab.vigie import lte as V, profil


def _c(dev, snr=12.0, d2=None, chk=None):
    return {"clock_dev_ppm": dev, "clock_dev_hz": dev * 1000.0, "snr_db": snr, "clock_recheck_ppm": d2, "clock_check": chk}


def test_low_snr_is_weak():
    f = V.clock_findings(_c(0.2, snr=1.5, d2=0.15, chk="confirmée"))
    assert f[0]["level"] == "faible" and "trop faible" in f[0]["text"]


def test_confirmation_needs_close_values():
    assert V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"))[0]["level"] == "fort"
    f = V.clock_findings(_c(0.2, d2=0.15, chk="confirmée"))
    assert f[0]["level"] == "moyen" and "pas au même point près" in f[0]["text"]
    assert V.clock_findings(_c(2.0, d2=1.85, chk="confirmée"))[0]["level"] == "fort"   # 10 % de l'écart


def test_history():
    unstable = [(1.7e9, 6.6, 0.3), (1.7e9 + 9e5, 1.2, 1.0)]
    f = V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"), unstable)
    assert f[0]["level"] == "moyen" and "mesure instable" in f[0]["text"]
    steady = [(1.7e9, 0.21, 10.0), (1.7e9 + 9e5, 0.19, 10.0)]
    f = V.clock_findings(_c(0.2, d2=0.195, chk="confirmée"), steady)
    assert f[0]["level"] == "fort" and "Même écart" in f[0]["text"]


def test_profile_needs_more_than_one_hardware_sign():
    one = [{"findings": [{"level": "fort", "code": "horloge", "text": ""}]}]
    assert profil.profile(one, [], "fort")["kind"] == "indetermine"
    two = [{"findings": [{"level": "fort", "code": "horloge", "text": ""}, {"level": "fort", "code": "dc", "text": ""}]}]
    assert profil.profile(two, [], "fort")["kind"] == "imsi_catcher"
    assert vigie.verdict([{"level": "fort"}]) == "fort"
