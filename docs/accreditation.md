# Posudky, akreditácie a sezóny

Doménové pravidlá, podľa ktorých databáza počíta akreditačný progres.

## Posudky

Feedback so `source.type = "adjudicator"` sa v UI zobrazuje ako posudok rozhodca → rozhodca. Ak niektorá odpoveď obsahuje hodnotu `Pozitívny`, `Neutrálny` alebo `Negatívny`, import ju uloží do samostatného poľa `adjudicator_assessment`. Feedback so `source.type = "team"` ostáva ako debaterský feedback a na detaile rozhodcu sa zobrazuje oddelene, vždy s úplnými odpoveďami.

Posudky majú expiráciu 365 dní od `created_at` z Tabbycatu. Expirované a archivované posudky zostávajú dostupné, ale nerátajú sa do aktuálnych akreditačných počítadiel. Pri zvýšení akreditácie sa uzavrie aktuálny `AccreditationCycle`, otvorí nový a staré posudky ostanú v archíve.

Pozitívny posudok sa ráta na najbližší vyšší level kandidáta. Posudok sa ráta
iba vtedy, ak má posudzovateľ explicitne priradené oprávnenie na cieľový stupeň
v časti `Správa → Posudzovatelia`; samotná výška akreditácie už oprávnenie
automaticky nevytvára. Neutrálny posudok sa zobrazuje, ale neráta sa do pomeru
pozitívnych posudkov.

`score` z Tabbycatu sa v aplikácii nepoužíva: neukladá sa do samostatného modelového poľa, nezobrazuje sa, nefiltrovať podľa neho a nevstupuje do výpočtov. Ak príde v payloade, ostane len v sanitizovanom import logu.

Sezóna turnaja sa preferuje z `tournament.season`, ak príde v payloade. Ak nepríde, aplikácia ju odvodí zo `created_at`: september až december ako `YYYY/YYYY+1`, január až august ako `YYYY-1/YYYY`.

## Sezóny a akreditácie

`Season` je globálna sezóna nezávislá od ligy: má názov (`2025/2026`), slug a
dátumový rozsah. Sezóna trvá od **1. septembra do 31. augusta** nasledujúceho
roka (`registry/seasons.py`). `ActivityLeagueSeason` je ligový výsek globálnej
sezóny. Turnaje ostávajú pod ligou, ale sezóna je nad ňou.

Akreditačný míľnik (`JudgeAccreditationMilestone`) patrí do sezóny podľa
`achieved_on`, nikdy nie podľa naviazaného turnaja. Väzba na turnaj je
nepovinná (akreditácia udelená priamo v aplikácii žiadny turnaj nemá) a môže
ukazovať na inú ligu alebo inú sezónu, takže sa používa len ako pôvod dát.
Sezóna sa dopĺňa automaticky pri ukladaní; hromadné importy ju priraďujú cez
`assign_milestone_seasons`.

Karta `Debaty → Akreditačný progres` preto počíta akreditácie podľa dátumu
získania naprieč ligami. Filter ligy, regiónu a turnaja sa vzťahuje len na
rebríček rozhodovania, nie na počty akreditácií.

Opravu alebo doplnenie sezón na existujúcich dátach spustí:

```bash
python manage.py sync_accreditation_seasons          # dry-run
python manage.py sync_accreditation_seasons --commit
```

Rovnaké pravidlo používajú aj `derive_season` pre turnaje z Tabbycatu a oba
importy z XLSX. Všetky volajú `registry.seasons.season_name_for_date`, takže
hranica sezóny je v aplikácii na jednom mieste.
