# Cellules standard ETRI 0,5 µm à 12 pistes avec des outils libres — guide d'utilisation

{{pkg}} · {{date}}

Ce guide fait passer un petit circuit, un compteur 4 bits, par les outils libres pris en charge par le paquet :
simulation RTL, synthèse, simulation au niveau portes et analyse temporelle statique avec Yosys et OpenSTA,
simulation d'une cellule au niveau transistor avec ngspice, DRC et extraction du dessin avec magic, LVS avec
netgen, et visualisation du dessin dans KLayout. Toutes les commandes ci-dessous ont été exécutées sur le
paquet lors de la génération de ce guide, et tous les chiffres proviennent de cette exécution. Les commandes
et les fichiers se trouvent dans `examples/counter4/` ; le script `run.sh` de ce dossier les exécute toutes.

## 1. Prérequis

| Outil | Utilisation | Version vérifiée |
|---|---|---|
| Yosys | simulation RTL et portes, synthèse | {{v_yosys}} |
| OpenSTA (`sta`) | analyse temporelle statique | {{v_sta}} |
| ngspice | simulation des cellules au niveau transistor | {{v_ngspice}} |
| magic 8.3 | dessin des masques, DRC, extraction | {{v_magic}} |
| netgen 1.5 | LVS | netgen 1.5 |
| Module Python KLayout (`pip install klayout`) | images du dessin | {{v_klayout}} |
| Python 3 | petits scripts d'aide | Python 3.9 ou plus récent |

Les outils sont cherchés dans le `PATH`. Pour utiliser d'autres installations, définissez `YOSYS`, `STA`,
`NGSPICE`, `MAGIC`, `NETGEN` ou `PYTHON` avant de lancer `run.sh`.

Décompressez le paquet et placez-vous dans l'exemple :

```bash
unzip ETRI05_12T_openflow_v1.0.zip
cd ETRI05_12T_openflow_v1.0/examples/counter4
```

Les dossiers du paquet utilisés ici :

| Dossier | Contenu |
|---|---|
| `lib/` | caractérisation temporelle Liberty : l'original ETRI TT et 25 coins PVT |
| `lef/`, `gds/` | vue abstraite et dessin complet des 38 cellules |
| `verilog/` | modèles fonctionnels des cellules |
| `spice/` | netlists ngspice (schéma, PEX ETRI), modèles de coins, bancs de test des cellules |
| `magic/`, `netgen/` | fichier technologique et cellules magic, configuration LVS netgen |
| `def/`, `openroad/` | un exemple placé-routé, paramètres RC des fils pour OpenROAD |
| `doc/` | recueil de fiches et une fiche technique par cellule |

## 2. Le circuit

`counter4.v` compte quand `en` vaut 1, se remet à zéro quand `rst_n` vaut 0 et met `carry` à 1 à 15 :

```verilog
{{file:counter4.v}}
```

`tb_counter4.v` le pilote. Yosys ne simule que du code synthétisable ; le stimulus est donc un petit circuit
plutôt qu'un bloc `initial` : il maintient `en` à 0 pendant un cycle (le cycle 6).

```verilog
{{file:tb_counter4.v}}
```

## 3. Simulation RTL (Yosys)

La commande `sim` de Yosys bascule l'horloge, maintient la remise à zéro pendant le premier cycle et écrit
une forme d'onde VCD :

```bash
yosys -q -p "read_verilog counter4.v tb_counter4.v; prep -top tb_counter4; sim -clock clk -resetn rst_n -n 24 -vcd rtl.vcd"
```

Ouvrez `rtl.vcd` dans un visualiseur de formes d'onde (par exemple GTKWave). Le compteur s'arrête pendant
un cycle quand `en` vaut 0, et `carry` vaut 1 quand `q` = 15 :

![Simulation RTL de counter4](figures/rtl_waveform.png)

Un simulateur événementiel comme Icarus Verilog peut exécuter un banc de test classique avec des blocs
`initial` ; il n'était pas disponible sur la machine de génération et n'est donc pas montré ici.

## 4. Synthèse (Yosys)

`synth.tcl` projette le circuit sur les cellules ETRI. `dfflibmap` choisit les bascules dans le fichier
Liberty, `abc` les portes logiques, `hilomap` les cellules de constante :

```tcl
{{file:synth.tcl}}
```

```bash
LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib yosys -c synth.tcl > synth.log
```

Résultat ({{ncells}} cellules, {{area}} µm²) :

| Cellule | Nombre | Surface (µm²) |
|---|---|---|
{{rows:cells}}

Les bascules sont des DFFSRX1 car le compteur a une remise à zéro asynchrone ; leurs entrées de mise à un sont
reliées à 1 par des TIEHIX1. La netlist est écrite dans `counter4.yosys.v`.

## 5. Simulation au niveau portes (Yosys)

La netlist synthétisée est simulée avec le même stimulus. `read_liberty` transforme la fonction Liberty de
chaque cellule en modèle de simulation :

```text
{{file:gate_sim.ys}}
```

```bash
yosys -q -s gate_sim.ys
python3 vcd_compare.py rtl.vcd gate.vcd q carry
```

`vcd_compare.py` compare les deux formes d'onde à chaque front montant d'horloge : {{vcd_edges}} fronts,
{{vcd_result}}.

## 6. Analyse temporelle statique (OpenSTA)

`counter4.sdc` fixe une horloge de 20 ns, des retards d'entrée et de sortie de 2 ns, une transition d'entrée
de 0,5 ns et une charge de 0,05 pF sur les sorties :

```tcl
{{file:counter4.sdc}}
```

`sta.tcl` lit un coin Liberty (`LIB`), la netlist et les contraintes, affiche les chemins les plus critiques
puis les seuls chemins de bascule à bascule :

```tcl
{{file:sta.tcl}}
```

```bash
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$c.lib sta -no_splash -exit sta.tcl > sta_$c.rpt
done
```

| Coin | Setup le plus critique (ns) | Hold / removal le plus critique (ns) | Setup bascule (ns) | Hold bascule (ns) |
|---|---|---|---|---|
{{rows:sta}}

Toutes les marges (slack) sont positives. Les valeurs de hold les plus critiques viennent de la broche de
remise à zéro, ainsi que la valeur de setup la plus critique là où elle est inférieure au setup des bascules :
`rst_n` est une entrée asynchrone avec un retard d'entrée de 2 ns, et OpenSTA vérifie son relâchement par
rapport à l'horloge (contrôles recovery et {{min_check}} de DFFSRX1). Les chemins de hold de bascule à bascule
ont beaucoup plus de marge. En SS, les cellules sont plus lentes et le temps de removal plus long ; la marge
de removal y est donc la plus faible.

Il s'agit d'une analyse avant placement : les fils sont idéaux. Pour l'analyse après placement, lisez les
parasites des fils avec `read_spef` après `read_sdc` ; `examples/shift_reg_8bit/` le fait avec des fichiers
SPEF pour les coins RC typique, meilleur et pire. Pour utiliser un autre des 25 coins PVT, changez le nom de
fichier ; les noms sont de la forme `<procédé>_<tension>v_<température>c`, avec procédé tt, ss, ff, sf ou fs,
tension 4p50, 5p00 ou 5p50 et température m40, 27 ou 85.

## 7. Simulation d'une cellule (ngspice)

`inv_delay.sp` simule INVX1 à partir de sa netlist extraite par ETRI avec le modèle ETRI TT, pour une
transition d'entrée de {{inv_slew}} ns et une charge de {{inv_load}} pF — un point de la table Liberty :

```spice
{{file:inv_delay.sp}}
```

```bash
ngspice -b inv_delay.sp > inv_delay.log
```

| | ngspice (ns) | Liberty TT (ns) | Écart |
|---|---|---|---|
| Retard descendant (tpHL) | {{tphl}} | {{lib_fall}} | {{d_fall}} |
| Retard montant (tpLH) | {{tplh}} | {{lib_rise}} | {{d_rise}} |

![Entrée et sortie d'INVX1 dans ngspice](figures/inv_delay.png)

Les modèles ETRI sont des cartes HSPICE avec ACM=2. ngspice n'a pas d'ACM ; la netlist de schéma
`spice/etri05_12t.spice` donne donc explicitement les surfaces et périmètres de jonction ; les netlists PEX
contiennent déjà les capacités de jonction. `spice/tb/` contient un banc de test fonctionnel pour chaque
cellule, par exemple :

```bash
cd ../../spice/tb && ngspice -b tb_NAND2X1_pex.sp
```

## 8. DRC et extraction du dessin (magic)

`magic_nand2.tcl` charge NAND2X1 avec la technologie du paquet, lance la DRC et extrait une netlist SPICE :

```tcl
{{file:magic_nand2.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic.log
```

Erreurs DRC : {{drc}}. La netlist extraite est `NAND2X1.spice`. Pour travailler de façon interactive, lancez
`magic -rcfile ../../magic/etri05.magicrc NAND2X1`. La DRC de magic reprend une partie des règles ETRI
(largeur, espacement, recouvrement) ; la DRC de validation finale utilise le jeu de règles Calibre d'ETRI.

![Dessin de NAND2X1 (vue KLayout du GDS du paquet)](figures/nand2x1.png)

## 9. LVS (netgen)

netgen compare la netlist extraite avec la netlist de schéma du paquet :

```bash
netgen -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs.out
```

Résultat : {{lvs_text}}. Cinq cellules (NOR2X1, AOI21X1, OAI21X1, OAI22X1, TBUFX2) ne diffèrent du schéma que
par l'ordre des transistors en série ou par des grilles divisées ; le jeu de règles Calibre d'ETRI les accepte
grâce à la reconnaissance de portes, netgen les signale.

## 10. Vues du dessin (KLayout)

`klayout_view.py` utilise le module Python KLayout pour dessiner la cellule NAND2X1 et l'exemple placé-routé
du paquet (`def/shift_reg_8bit.def` avec les fichiers LEF et le GDS des cellules) :

```bash
python3 klayout_view.py
```

![Exemple placé-routé lu depuis le DEF](figures/def_example.png)

Pour placer et router votre propre circuit avec OpenROAD, utilisez les fichiers LEF du paquet et les
paramètres RC des fils de `openroad/etri05_rc_<corner>.tcl` (issus des données d'empilement des métaux
d'ETRI : typique, meilleur, pire). OpenROAD n'était pas disponible sur la machine de génération ; l'annexe B
donne les commandes habituelles, non vérifiées ici.

## 11. Dépannage

| Problème | Solution |
|---|---|
| Le courriel refuse le zip | Gmail et d'autres bloquent les fichiers `.lib`, même dans un zip. Partagez le zip par un lien. |
| `netgen` ne trouve pas `libtcl` | Ajoutez le dossier de la bibliothèque Tcl à `LD_LIBRARY_PATH`. |
| `sta: command not found` | OpenSTA est rarement fourni en paquet ; compilez-le depuis les sources et définissez `STA`. |
| magic ne trouve pas les cellules | Lancez magic avec `-rcfile ../../magic/etri05.magicrc` ; il charge la technologie et ajoute `magic/mag` au chemin. |
| Avertissements ngspice sur `acm` | Normal : les cartes sont au format HSPICE ACM=2. Utilisez `spice/etri05_12t.spice` ou les netlists PEX comme ci-dessus. |
| Marges différentes selon l'outil | Comparez d'abord le modèle des fils : fils idéaux, SPEF ou RC par couche. |

## Annexe A. Cellules

| Cellule | Fonction (Liberty) | Surface (µm²) |
|---|---|---|
{{rows:celllist}}

## Annexe B. Flot OpenROAD (non vérifié)

```tcl
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_tech.lef
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std.lef
read_liberty ../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib
read_verilog counter4.yosys.v
link_design counter4
read_sdc counter4.sdc
source ../../openroad/etri05_rc_typical.tcl
initialize_floorplan -utilization 50 -site core
place_pins -hor_layers MET3 -ver_layers MET2
global_placement
detailed_placement
global_route
detailed_route
estimate_parasitics -global_routing
report_checks
```

Le site (`core`) et les directions de routage (MET2 vertical, MET3 horizontal) proviennent du LEF technologique.
