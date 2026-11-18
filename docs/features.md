# Funkcie rozhrania

Detaily jednotlivých funkcií v aplikácii.

## Export emailov

V záložke **Profily** tlačidlo **Exportovať emaily** pripraví adresy aktívnych,
neaktívnych alebo všetkých rozhodcov, prípadne zúžené aktuálnym vyhľadávaním.
Export je dostupný každému s oprávnením `view_judgeprofile` a zahŕňa všetky stránky
výsledkov. Predvolene používa primárne adresy; ďalšie emaily možno zahrnúť prepínačom.
Duplicity a neplatné adresy sa automaticky vynechajú a zobrazia v prehľade.
Adresy možno kopírovať s čiarkami alebo bodkočiarkami a stiahnuť ako TXT alebo CSV.
Súbory vznikajú v prehliadači z rovnakého výsledku ako náhľad; adresy sa neukladajú
do trvalého úložiska prehliadača.

## Vzhľad

Ikona mesiaca alebo slnka v hlavičke prepína medzi svetlým a tmavým režimom,
aj pred prihlásením. Bez uloženej voľby vzhľad sleduje nastavenie zariadenia.
Manuálny výber sa ukladá v prehliadači a synchronizuje medzi otvorenými kartami.
Farby rozhrania sú definované v `app.css`; `theme.js` nastaví vzhľad pred
načítaním štýlov, aby stránka nepreblikla opačnou témou.
