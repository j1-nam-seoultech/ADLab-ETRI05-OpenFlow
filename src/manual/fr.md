# Cellules standard ETRI 0,5 µm 12 pistes avec des outils open source — guide d'utilisation

{{pkg}} · {{date}}

Ce guide fait passer un circuit — un multiplieur 8 × 8 — du Verilog jusqu'à un dessin placé, routé et vérifié,
avec les outils open source pris en charge par le paquet. En chemin, il explique ce que chaque outil lit et
écrit, comment lire chaque fichier de résultat et à quoi ressemble le dessin. Toutes les commandes de ce guide
ont été exécutées sur le paquet lors de la génération du guide ; tous les chiffres, extraits et images
proviennent de cette exécution.

La chaîne d'outils, dans l'ordre des chapitres :

- **Simulation RTL** (Yosys) — le Verilog fait-il ce que l'on veut ?
- **Synthèse** (Yosys) — transformer le Verilog en cellules standard ETRI
- **Simulation au niveau portes** (Yosys) — la netlist de cellules se comporte-t-elle toujours de la même façon ?
- **Analyse temporelle statique** (OpenSTA) — est-ce assez rapide, avant et après le dessin, dans plusieurs coins ?
- **Placement et routage** (OpenROAD) — ranger les cellules en rangées, construire l'arbre d'horloge et tracer les fils
- **DRC** (magic) — les règles de dessin sont-elles respectées ?
- **LVS** (netgen) — le dessin réalise-t-il exactement la netlist ?
- **Simulation d'une cellule** (ngspice) — que fait une cellule au niveau transistor ?
- **Vues du dessin** (KLayout, magic) — regarder les cellules et les blocs

Tous les fichiers se trouvent dans `examples/mult8/`. Le script `run.sh` de ce dossier exécute toute la chaîne.

## 1. Avant de commencer

### 1.1 Outils

| Outil | Utilisation | Version vérifiée |
|---|---|---|
| Yosys | simulation RTL et au niveau portes, synthèse | {{v_yosys}} |
| OpenSTA (`sta`) | analyse temporelle statique | {{v_sta}} |
| ngspice | simulation au niveau transistor | {{v_ngspice}} |
| magic 8.3 | visualisation/édition du dessin, DRC, extraction | {{v_magic}} |
| netgen 1.5 | LVS (comparaison de netlists) | netgen 1.5 |
| KLayout (application et module Python, `pip install klayout`) | visualisation du dessin, images | {{v_klayout}} |
| Python 3 | scripts d'aide | Python 3.9 ou plus récent |
| OpenROAD | plan de masse, placement, arbre d'horloge, routage (chapitre 8) | {{v_openroad}} |

Les outils sont cherchés dans le `PATH`. Pour utiliser d'autres installations, définissez `YOSYS`, `STA`,
`NGSPICE`, `MAGIC`, `NETGEN`, `OPENROAD` ou `PYTHON` avant de lancer `run.sh`.

OpenROAD est rarement fourni par les distributions Linux. Un binaire précompilé est disponible sur le canal
conda `litex-hub` et s'installe dans un dossier personnel, sans droits d'administrateur :

```bash
conda create -y -p ~/tools/openroad-env -c litex-hub -c conda-forge openroad
export OPENROAD=~/tools/openroad-env/bin/openroad
```

Sans OpenROAD, `run.sh` saute l'étape de placement et routage et utilise le dessin routé fourni avec le paquet
(`mult8.def`, `mult8.gds`, …) ; tous les chapitres suivants fonctionnent donc quand même.

### 1.2 Décompresser et tout exécuter

```bash
unzip {{pkgdir}}.zip
cd {{pkgdir}}/examples/mult8
./run.sh
```

`run.sh` affiche une ligne par étape ; la sortie complète se trouve en annexe B. Chaque chapitre ci-dessous
exécute une étape à la main, pour que vous puissiez voir les fichiers et les modifier.

### 1.3 Contenu du paquet

| Dossier | Contenu |
|---|---|
| `lib/` | modèles temporels Liberty : l'original ETRI TT et 25 coins PVT |
| `lef/` | dessin abstrait (taille, broches, obstructions) des 38 cellules et des couches de routage |
| `gds/` | dessin complet des masques des cellules et table de correspondance des couches GDS |
| `verilog/` | modèles fonctionnels des cellules |
| `spice/` | netlists ngspice (schéma et extraction ETRI), modèles de coins, un banc de test par cellule |
| `magic/`, `netgen/` | fichier technologique et cellules magic, configuration LVS netgen |
| `klayout/` | `etri05.lyp` : noms et couleurs des couches pour KLayout |
| `def/`, `openroad/` | un second exemple routé (DEF), paramètres RC des fils pour OpenROAD |
| `examples/` | le multiplieur de ce guide (`mult8/`) et un registre à décalage avec balayage des coins (`shift_reg_8bit/`) |
| `doc/` | ce guide, le recueil de fiches et une fiche technique par cellule |

### 1.4 Cinq notions que vous allez rencontrer

**Cellules standard et rangées.** Chaque porte logique est un dessin préétabli de même hauteur (une *rangée*).
Les cellules sont placées côte à côte dans des rangées ; les rails d'alimentation en haut (VDD) et en bas (VSS)
de chaque cellule se rejoignent en lignes continues, et une rangée sur deux est retournée pour que deux rangées
voisines partagent un rail.

**Liberty et coins PVT.** Un fichier Liberty décrit, pour chaque cellule, sa fonction logique, la capacité de
ses entrées et des tables de délai en fonction du temps de transition d'entrée et de la charge de sortie. Les
valeurs dépendent du procédé (P : transistors lents / typiques / rapides), de la tension d'alimentation (V) et
de la température (T). Chaque combinaison est un *coin* ; le paquet contient le coin ETRI TT et 25 autres.

**Setup, hold et marge (slack).** Une bascule a besoin que son entrée de données soit stable un certain temps
avant le front d'horloge (*setup*) et un certain temps après (*hold*). La *marge* (slack) est la réserve :
positive signifie que l'exigence est respectée. Le setup se vérifie dans le coin le plus lent, le hold dans le
plus rapide.

**Parasites.** Après le dessin, chaque fil ajoute de la résistance et de la capacité. Elles sont écrites dans
un fichier SPEF que l'outil d'analyse temporelle lit pour mettre à jour les délais.

**DRC et LVS.** La DRC (design rule check, vérification des règles de dessin) contrôle la géométrie par rapport
aux règles du procédé (largeurs, espacements, recouvrements). Le LVS (layout versus schematic) extrait les
transistors et les connexions du dessin et les compare à la netlist.

## 2. La bibliothèque en bref

### 2.1 Le dessin d'une cellule

![NAND2X1 : contour, hauteur de rangée, rails d'alimentation et broches](figures/cell_annotated.png)

L'image montre NAND2X1 tirée du GDS du paquet, avec le fichier de couches KLayout. Le rectangle rose est le
contour de la cellule issu du LEF (la *boîte d'aboutement*) : 36 µm de haut pour toutes les cellules, et une
largeur multiple du site de 3,2 µm. Les transistors PMOS se trouvent dans le caisson n en haut, les NMOS en bas ;
les deux lignes rouges verticales sont les grilles (POLY1). Les entrées A et B et la sortie Y sont des broches
MET1 au milieu de la cellule, que le routeur atteint par un VIA1 depuis MET2.

### 2.2 Couches

| Couche | Couche/type de données GDS | Utilisation |
|---|---|---|
| NWELL | {{gds:NWELL}} | caisson n (substrat des PMOS) |
| ACT | {{gds:ACT}} | zone active (source, drain, canal) |
| POLY1 | {{gds:POLY1}} | polysilicium de grille |
| NSD / PSD | {{gds:NSD}} / {{gds:PSD}} | implantation n+ / p+ |
| CONT | {{gds:CONT}} | contact de la zone active ou du poly vers MET1 |
| MET1 | {{gds:MET1}} | métal 1 : câblage des cellules, broches, rails d'alimentation |
| VIA1 | {{gds:VIA1}} | via MET1–MET2 |
| MET2 | {{gds:MET2}} | métal 2 : routage vertical |
| VIA2 | {{gds:VIA2}} | via MET2–MET3 |
| MET3 | {{gds:MET3}} | métal 3 : routage horizontal |
| MET1TXT / MET2TXT / MET3TXT | {{gds:MET1TXT}} / {{gds:MET2TXT}} / {{gds:MET3TXT}} | étiquettes de broches et de nets |

Pour ouvrir un GDS avec ces noms et ces couleurs : `klayout -l ../../klayout/etri05.lyp <file.gds>`.

### 2.3 La vue LEF d'une cellule

Les outils de placement et routage n'ont pas besoin des transistors, seulement du contour, des broches et des
obstructions. C'est le LEF :

```text
{{out:lef}}
```

`SIZE 9.6 BY 36` est le contour en µm, `SITE core` la grille de placement, `SYMMETRY X Y` autorise le
retournement. Chaque `PIN` donne sa direction et les rectangles (`RECT x1 y1 x2 y2`, en µm) où le routeur peut
se connecter sur la couche indiquée.

### 2.4 La vue Liberty d'une cellule

Les outils d'analyse temporelle lisent le Liberty. Voici la table de délai de montée de la sortie d'INVX1 dans
le fichier ETRI TT :

```text
{{out:liberty}}
```

`index_1` est le temps de transition d'entrée (ns), `index_2` la charge de sortie (pF) ; `values` contient une
ligne par transition d'entrée et une colonne par charge, en ns. Un outil interpole entre les points. La même
table existe pour le délai de descente et pour les temps de transition de sortie. L'image montre la ligne du
milieu de cette table et de la même table dans les coins lent et rapide :

![Délai d'INVX1 en fonction de la charge dans trois coins](figures/delay_corners.png)

### 2.5 Choisir un coin

Les 25 fichiers de coins s'appellent `…_std_<process>_<voltage>v_<temperature>c.lib`, avec le procédé tt, ss,
ff, sf ou fs, la tension 4p50, 5p00 ou 5p50 et la température m40, 27 ou 85. Pour une vérification rapide,
utilisez-en trois :

| Objectif | Coin | Pourquoi |
|---|---|---|
| nominal | `tt` (original ETRI, 5,0 V, 25 °C) | silicium typique |
| setup (est-ce assez rapide ?) | `ss_4p50v_85c` | transistors lents, tension basse, chaud |
| hold (quelque chose est-il trop rapide ?) | `ff_5p50v_m40c` | transistors rapides, tension haute, froid |

## 3. Le circuit d'exemple

`mult8.v` multiplie deux nombres de 8 bits. Les entrées et la sortie passent par des registres : `a` et `b`
sont capturés sur un front d'horloge, et le produit `p` apparaît au front suivant. Entre les registres d'entrée
et de sortie se trouve de la logique pure — c'est le chemin dont nous allons mesurer la vitesse.

```verilog
{{file:mult8.v}}
```

`tb_mult8.v` le pilote et le vérifie. Yosys ne simule que du code synthétisable ; le test est donc lui-même un
petit circuit : un LFSR de 16 bits produit à chaque cycle de nouvelles valeurs pseudo-aléatoires de `a` et `b`,
un produit de référence est retardé comme dans le circuit, et `err` compte chaque cycle où `p` diffère. `ok`
passe à 1 dès que le premier résultat est valide et y reste tant qu'il n'y a pas d'erreur.

```verilog
{{file:tb_mult8.v}}
```

## 4. Simulation RTL (Yosys)

```bash
yosys -q -p "read_verilog mult8.v tb_mult8.v; prep -top tb_mult8; sim -clock clk -resetn rst_n -n 40 -vcd rtl.vcd"
```

`prep` élabore le circuit, `sim` fait basculer `clk`, maintient `rst_n` à 0 pendant le premier cycle, exécute
40 cycles et écrit tous les signaux dans `rtl.vcd` (à ouvrir avec n'importe quel visualiseur VCD, par exemple
GTKWave). Les premiers cycles :

![Simulation RTL : a et b changent à chaque cycle, p suit deux fronts d'horloge plus tard, err reste à 0](figures/rtl_waveform.png)

Lisez de gauche à droite : après la remise à zéro, `a` = 225 et `b` = 172 ; deux fronts d'horloge plus tard,
`p` = 38700 = 225 × 172. `ok` monte quand le premier produit est valide et `err` reste à 0 : le RTL est correct.

## 5. Synthèse (Yosys)

`synth.tcl` transforme le Verilog en une netlist de cellules ETRI :

```tcl
{{file:synth.tcl}}
```

Ligne par ligne : `synth` optimise la logique de façon générique (le `*` devient des additionneurs) ;
`dfflibmap` remplace les bascules par des bascules de la bibliothèque ; `abc` projette la logique sur les
portes de la bibliothèque en tenant compte de leurs délais (`-D` est le délai visé en ps) ;
`hilomap -singleton` crée un seul TIEHIX1 pour les constantes à 1 ; `splitnets` et `opt_clean -purge` laissent
une netlist propre que tous les outils savent lire ; `stat` affiche le nombre de cellules et la surface.

```bash
LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib yosys -c synth.tcl > synth.log
```

Résultat : {{ncells}} cellules, {{area}} µm² de surface de cellules ({{area_mm2}} mm²) :

| Cellule | Nombre | Surface (µm²) |
|---|---|---|
{{rows:cells}}

Les {{nff}} bascules sont des DFFSRX1 car les registres ont une remise à zéro asynchrone ; leurs entrées de
mise à un inutilisées sont reliées à 1 par l'unique TIEHIX1. Les portes XOR/XNOR sont les bits de somme des
additionneurs, les portes NAND/NOR/AOI/OAI les retenues et les produits partiels. La netlist est
`mult8.yosys.v`.

## 6. Simulation au niveau portes (Yosys)

```text
{{file:gate_sim.ys}}
```

```bash
yosys -q -s gate_sim.ys
python3 vcd_compare.py rtl.vcd gate.vcd p ok err
```

`read_liberty` transforme la fonction logique de chaque cellule du fichier Liberty en modèle de simulation ;
la netlist tourne donc avec le même stimulus. `vcd_compare.py` compare les deux chronogrammes à chaque front
montant de l'horloge : {{vcd_edges}} fronts, {{vcd_result}}.

## 7. Analyse temporelle avant le dessin (OpenSTA)

### 7.1 Contraintes

`mult8.sdc` indique à l'outil d'analyse temporelle ce que signifie « assez rapide » :

```tcl
{{file:mult8.sdc}}
```

Une horloge de {{clock_ns}} ns ({{clock_mhz}} MHz). Les entrées arrivent 5 ns après un front d'horloge, les
sorties doivent être prêtes 5 ns avant le suivant, les entrées commutent en 0,5 ns et chaque sortie attaque
0,05 pF.

### 7.2 Le script d'analyse temporelle

```tcl
{{file:sta.tcl}}
```

Il lit un coin Liberty (`LIB`), une netlist (`NETLIST`) et les contraintes, et — après le dessin — les
parasites des fils (`SPEF`). Il affiche d'abord le chemin critique de bascule à bascule, puis le pire chemin
de chaque groupe, et imprime les pires marges.

```bash
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$c.lib NETLIST=mult8.yosys.v SPEF= \
    sta -no_splash -exit sta.tcl > sta_pre_$c.rpt
done
```

| Coin | Marge de setup bascule (ns) | Marge de hold bascule (ns) | Pire setup (ns) | Pire hold (ns) |
|---|---|---|---|---|
{{rows:sta_pre}}

Toutes les marges sont positives dans les trois coins : le multiplieur fonctionne à {{clock_mhz}} MHz même avec
du silicium lent à 4,5 V et 85 °C. Les fils sont encore idéaux ici ; le chapitre 11 les ajoute.

## 8. Placement et routage (OpenROAD)

### 8.1 Ce que fait cette étape

```bash
$OPENROAD -no_init -exit pnr.tcl > pnr.log
G=../../gds/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
cp mult8.def mult8_route.def
python3 fix_via_stack.py mult8_route.def mult8.def ../../openroad/etri05_tech_openroad.lef \
  ../../openroad/etri05_std_openroad.lef $G.gds $G.layermap mult8
python3 def2gds.py mult8.def ../../openroad/etri05_tech_openroad.lef ../../openroad/etri05_std_openroad.lef \
  $G.gds $G.layermap mult8 mult8.gds
for c in typical best worst; do
  python3 def2spef.py mult8.def ../../openroad/etri05_std_openroad.lef ../../openroad/etri05_rc_$c.tcl mult8_$c.spef
done
```

`pnr.tcl` prend la netlist synthétisée `mult8.yosys.v` ; `fix_via_stack.py` répare son DEF (8.5), et les deux
autres scripts d'aide transforment le DEF en GDS et en fichiers SPEF. Ensemble, ils écrivent :

| Fichier | Écrit par | Contenu |
|---|---|---|
| `mult8.def` | `pnr.tcl`, `fix_via_stack.py` | le bloc placé et routé : puce, rangées, position de chaque cellule, chaque fil et chaque via (après la réparation de 8.5) |
| `mult8_route.def` | `pnr.tcl` | le même bloc tel que le routeur l'a écrit, avant la réparation |
| `mult8_pnr.v` | `pnr.tcl` | la netlist après P&R : les cellules synthétisées, les tampons de l'arbre d'horloge et de hold, et les cellules de remplissage |
| `route_drc.rpt` | `pnr.tcl` | violations de règles laissées par le routeur détaillé (vide s'il n'y en a pas) |
| `pnr.log` | `pnr.tcl` | le journal d'OpenROAD, qui se termine par la marge dans les trois coins et le nombre de violations de routage |
| `mult8.gds` | `def2gds.py` | le dessin complet des masques : dessins des cellules issus du GDS du paquet, fils, vias et noms des broches |
| `mult8_typical.spef`, `mult8_best.spef`, `mult8_worst.spef` | `def2spef.py` | R et C des fils de chaque net dans les trois coins RC (chapitre 11) |

OpenROAD n'écrit pas lui-même de GDS : `def2gds.py` (module Python KLayout) place les dessins des cellules du
GDS du paquet sous les instances placées et ajoute les fils et vias routés avec les numéros de couches de la
table de correspondance, les noms des broches sur les couches de texte et une étiquette VDD/VSS sur l'anneau
d'alimentation. `def2spef.py` transforme chaque segment routé en une résistance et une capacité, avec les
valeurs par µm du fichier RC, et chaque via en une résistance.

Sur un PC de bureau, l'étape entière prend quelques minutes, surtout pour le routage détaillé.

### 8.2 Le script, étape par étape

```tcl
{{file:pnr.tcl}}
```

- **Lecture.** Les copies OpenROAD des LEF technologique et des cellules (8.3), les fichiers Liberty de trois
  coins (TT, SS 4,5 V 85 °C, FF 5,5 V −40 °C, nommés `tt`, `ss`, `ff`), la netlist, les contraintes et le RC
  des fils des trois coins RC (`openroad/etri05_rc_corners.tcl` : RC typique avec TT, pire avec SS, meilleur
  avec FF). Jusqu'à 26Q2, OpenROAD définit les coins avec `define_corners` ; les versions suivantes (26Q4)
  l'ont remplacé par `define_scene`, et le script utilise celui que l'OpenROAD installé possède.
- **Plan de masse.** `initialize_floorplan` crée un cœur carré pour {{or_util}} % d'occupation par les
  cellules, fait de rangées du site `core` (la hauteur de cellule de la bibliothèque), avec {{or_core_space}} µm
  autour pour l'anneau d'alimentation. `make_tracks` pose la grille de routage à partir des pas du LEF
  technologique ; `place_pins` répartit les 34 broches d'entrée/sortie sur le bord.
- **Alimentation.** `pdngen` trace un anneau MET2/MET3 autour du cœur, des rails MET1 le long de chaque rangée
  (par-dessus les rails VDD/VSS propres aux cellules) qui vont jusqu'à l'anneau, et des sangles horizontales
  MET3 qui traversent le cœur et rejoignent l'anneau. Il n'y a pas de sangles MET2 au-dessus des cellules :
  leurs broches d'entrée sont atteintes depuis MET2, et une sangle MET2 en recouvrirait certaines.
- **Placement.** `global_placement` répartit les cellules pour raccourcir les fils, `repair_design` corrige
  les limites de transition et de charge avec des tampons, `detailed_placement` aligne chaque cellule sur un
  site légal.
- **Arbre d'horloge.** `clock_tree_synthesis` construit un arbre tamponné avec les cellules `CLKBUFX*` pour
  que toutes les bascules reçoivent l'horloge presque au même moment. À partir d'ici, l'horloge est
  *propagée* : on utilise son instant d'arrivée réel à travers l'arbre au lieu d'un front idéal.
- **Réparation du hold.** `repair_timing -hold` ajoute des tampons de retard là où la donnée arrive trop tôt,
  dans les trois coins à la fois. C'est le coin lent qui compte le plus ici : son arbre d'horloge est plus
  lent, si bien qu'un chemin partant d'une entrée peut être trop rapide pour une bascule en SS alors qu'il est
  correct en TT (la remise à zéro asynchrone `rst_n` est un tel chemin).
- **Remplissage.** `filler_placement` remplit les sites vides avec des `FILLX*` pour que les caissons et les
  rails soient continus.
- **Routage.** `global_route` affecte chaque net à une grille grossière ; `detailed_route` trace les fils et
  vias exacts sur MET2 (vertical) et MET3 (horizontal). MET1 est laissé aux cellules : le routeur atteint une
  broche par un VIA1 posé sur le MET1 de la broche. La plage de couches est fixée une seule fois par
  `set_routing_layers`. À partir de 26Q2, OpenROAD la reprend pour le routage détaillé et s'arrête sur les
  anciennes options `-bottom_routing_layer`/`-top_routing_layer` de `detailed_route` ; les versions antérieures
  en ont encore besoin (sans elles, elles routent aussi sur MET1), donc le script ne les passe qu'à un
  `detailed_route` qui les accepte.
- **Résultats.** Les marges sont affichées par coin (fils estimés à partir du routage global), puis le DEF et
  la netlist sont écrits.

### 8.3 Deux fichiers LEF préparés pour OpenROAD

Le routeur détaillé (TritonRoute) a besoin de trois informations que les LEF ETRI ne donnent pas sous la forme
qu'il attend. Le paquet contient donc une copie OpenROAD de chaque LEF dans `openroad/` ; les originaux de
`lef/` ne sont pas modifiés. Les valeurs viennent du LEF ETRI et des règles DRC ETRI, rien n'est inventé :

| Fichier | Modification | Pourquoi |
|---|---|---|
| `etri05_tech_openroad.lef` | la règle de via du contact sur POLY1 est supprimée ; un via fixe (`VIA1_C`, `VIA2_C`) est ajouté pour chaque règle de via restante, construit à partir de la taille de coupe et des recouvrements de la règle elle-même | TritonRoute ne route que sur les couches métalliques et a besoin d'un via à une seule coupe pour chaque paire de couches |
| `etri05_tech_openroad.lef` | VIA2 reçoit `SPACING 0.6 LAYER VIA1` (et la même chose avec `SAMENET`) | règle ETRI 11.VIA2.S : VIA2 à au moins 0,6 µm de VIA1 et jamais empilé dessus ; le LEF ETRI ne contient pas cette règle |
| `etri05_std_openroad.lef` | les obstructions des cellules écrites `LAYER VIA1 SPACING 0.6` (les contacts sous MET1) deviennent de simples obstructions VIA1, chacune réduite de 0,2 µm de chaque côté | règle ETRI 9.VIA1.S : VIA1 à au moins 0,6 µm d'un contact. Le routeur ignore le 0,6 écrit sur l'obstruction et applique à la place son propre espacement VIA1 de 0,8 µm, ce qui laisse certaines broches d'entrée sans via légal ; 0,8 µm de l'obstruction réduite correspond exactement à 0,6 µm du contact |

### 8.4 Le résultat

| Élément | Résultat |
|---|---|
| puce | {{die_w}} µm × {{die_h}} µm, {{rows}} rangées |
| composants placés | {{components}} : {{ncells}} cellules synthétisées, {{or_clkbuf}} tampons d'horloge, {{or_repair}} tampons de hold/réparation, {{or_fill}} cellules de remplissage |
| nets de signal | {{nets}}, routés sur MET2 et MET3 |
| longueur totale de fil routé | {{wire_len_mm}} mm, {{wire_c_pf}} pF (RC typique) |
| violations du routage détaillé | {{or_drt}} |
| marge dans OpenROAD, TT (setup / hold) | {{or_setup_tt}} ns / {{or_hold_tt}} ns |
| marge dans OpenROAD, SS (setup / hold) | {{or_setup_ss}} ns / {{or_hold_ss}} ns |
| marge dans OpenROAD, FF (setup / hold) | {{or_setup_ff}} ns / {{or_hold_ff}} ns |

La fin de `pnr.log` — la dernière passe de routage détaillé et les lignes de résumé affichées par `pnr.tcl` :

```text
{{out:pnr_log}}
```

`Total wire length` est détaillé par couche : tout le câblage est sur MET2 et MET3 ; MET1 ne porte aucun fil,
le routeur pose seulement un VIA1 sur chaque broche. Le résumé des vias montants compte les VIA1
(MET1 → MET2) et les VIA2 (MET2 → MET3). Les marges d'OpenROAD utilisent des fils estimés à partir du routage
global ; le chapitre 11 les recalcule avec OpenSTA à partir du SPEF des routes exactes, et c'est ce chiffre
qui fait foi.

![Le multiplieur routé (mult8.gds, KLayout avec le fichier de couches du paquet)](figures/mult8_layout.png)

Les rangées de cellules sont horizontales ; les zones actives vertes et les grilles rouges sont les
transistors, le MET1 bleu est le câblage des cellules, le MET2 magenta et le MET3 bleu-vert sont les fils de
signal ; l'anneau et les sangles MET2/MET3 transportent VDD et VSS. Un zoom sur le centre :

![Zoom sur le bloc routé](figures/mult8_zoom.png)

Le DEF décrit le même dessin sous forme de texte — puce, rangées, chaque cellule placée et chaque fil routé :

```text
{{out:def}}
```

`DIEAREA` et les coordonnées sont en 1/1000 µm. Une ligne `ROW` donne son origine, son orientation (N ou FS,
retournée) et son nombre de sites. Chaque composant a sa cellule et sa position ; chaque net liste ses broches
et les segments routés (`MET2 ( x y ) ( * y2 )` : un fil MET2 vertical, `*` répète la coordonnée précédente).

Pour voir le bloc dans le visualiseur propre à OpenROAD : `$OPENROAD -gui`, puis dans sa console Tcl
`read_lef …; read_def mult8.def` (les deux fichiers LEF de 8.3).

### 8.5 Réparation après le routage (`fix_via_stack.py`)

Le routeur détaillé d'OpenROAD peut laisser deux sortes d'erreurs que son propre rapport (`route_drc.rpt`) ne
liste pas, mais que les règles DRC ETRI interdisent :

- un VIA2 qui chevauche, ou approche de trop près, le VIA1 du même net sur une broche de cellule (règle
  11.VIA2.S : un VIA2 n'est jamais empilé sur un VIA1). Cela arrive avec OpenROAD 26Q2 et 26Q4 et, plus
  rarement, avec les versions antérieures ;
- une encoche plus étroite que l'espacement du métal à l'intérieur du MET2 ou du MET3 d'un même net (vue avec
  26Q4 : un court décroché MET3 à côté d'un VIA2).

`run.sh` garde donc le DEF du routeur sous le nom `mult8_route.def` et écrit le `mult8.def` réparé avec
`fix_via_stack.py` avant de produire le GDS et les fichiers SPEF. Le script construit le dessin avec
`def2gds.py`, déplace le VIA2 (ou le VIA1, qui doit rester sur sa broche) d'une courte distance en ligne droite
avec une liaison MET2/MET3 vers son ancienne place, et comble chaque encoche par un petit rectangle. Il ne garde
une modification que si le dessin autour ne gagne aucune erreur d'espacement, d'encoche ou de distance au
contact, ni de court-circuit avec un autre net. Les valeurs des règles viennent des LEF OpenROAD et de la table
des couches. S'il n'y a rien à réparer, `mult8.def` est une copie exacte de `mult8_route.def` ; si quelque chose
ne peut pas être réparé, le script arrête `run.sh`. Le bloc réparé est vérifié comme les autres aux chapitres 9
à 11, et le jeu de règles Calibre ou Assura d'ETRI reste la vérification finale.

## 9. DRC (magic)

### 9.1 Une cellule

```tcl
{{file:magic_nand2.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic_nand2.log
```

Erreurs DRC : {{drc_cell}}. `-dnull -noconsole` lance magic sans fenêtre ; le fichier rc charge la technologie
du paquet et la bibliothèque de cellules. Pour travailler avec la fenêtre, lancez
`magic -rcfile ../../magic/etri05.magicrc NAND2X1` (tapez `see no boundary` pour masquer la couche de contour) :

![magic avec NAND2X1 : palette des couches à droite, état DRC dans la barre de titre](figures/gui_magic.png)

### 9.2 Le bloc entier

```tcl
{{file:magic_block.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_block.tcl > magic_block.log
```

Erreurs DRC sur le multiplieur routé : {{drc_block}}. Le même script extrait les transistors et les connexions
du bloc dans `mult8_ext.spice` pour le LVS. Les règles magic sont un sous-ensemble des règles ETRI (largeurs,
espacements, recouvrements) ; la DRC de validation finale (sign-off) utilise le deck Calibre ETRI.

## 10. LVS (netgen)

### 10.1 Une cellule

```bash
netgen -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs_nand2.out
```

Résultat : {{lvs_cell}}. La netlist du dessin extraite par magic :

```spice
{{out:nand2_spice}}
```

Chaque ligne `M` est un transistor : drain, grille, source, substrat, modèle, largeur et longueur ;
`ad/as/pd/ps` sont les surfaces et périmètres de drain et de source mesurés sur le dessin. netgen apparie ces
quatre transistors avec le schéma de NAND2X1.

### 10.2 Le bloc entier

La netlist issue du P&R est du Verilog sans broches d'alimentation ; elle est donc d'abord écrite en SPICE avec
VDD et VSS connectés :

```bash
python3 verilog2spice.py mult8_pnr.v ../../spice/etri05_12t.spice mult8 > mult8_pnr.spice
netgen -batch source netgen_block.tcl
```

```text
{{out:pnr_spice}}
```

```tcl
{{file:netgen_block.tcl}}
```

Deux points sont bons à savoir. Les cellules de remplissage sont dans la netlist mais n'ont pas de transistors ;
netgen les aplatit (« Flattening unmatched subcell FILLX4 … » dans le journal est normal). Et les entrées
interchangeables sont déclarées permutables : quelques cellules dessinent leurs transistors en série dans un
autre ordre que le schéma, si bien que netgen peut apparier A avec B à l'intérieur de la cellule ; ce réglage
garde la comparaison du bloc cohérente. Résultat : {{lvs_block}}.

```text
{{out:lvs_block}}
```

La colonne de gauche est le dessin, celle de droite la netlist : le même nombre de chaque cellule, le même
nombre de composants et de nets.

## 11. Parasites des fils et analyse temporelle après le dessin

### 11.1 SPEF

```text
{{out:spef}}
```

Les fichiers SPEF viennent de `def2spef.py` (chapitre 8.1). L'en-tête donne les unités (ns, pF, Ω). Chaque
`*D_NET` est un net avec la capacité totale de ses fils ; `*CONN` liste les broches qu'il relie (`*I` broches
d'instances, `*P` ports, avec leur direction : `O` commande le net, `I` le charge), `*CAP` la capacité à chaque
nœud de l'arbre de fils et `*RES` la résistance entre les nœuds (un segment de fil ou un via). Les nœuds sont
nommés `net:number` ; un nœud situé sur une broche porte le nom de la broche. Les capacités des broches ne sont
pas dans le fichier : elles restent dans le Liberty (`PIN_CAP NONE`).

Il y a un fichier par coin RC de l'empilement métallique ETRI (`openroad/etri05_rc_<corner>.tcl`) : typique ;
meilleur (métal plus épais, R plus faible, mais plus haut au-dessus du substrat) ; pire (métal plus mince,
R plus forte, mais plus proche du substrat). Comme l'épaisseur et la hauteur varient ensemble, la capacité
varie beaucoup moins que la résistance d'un coin à l'autre ; la capacité totale des fils des trois fichiers est
dans le tableau de 11.2.

### 11.2 Analyse temporelle avec les fils

```bash
for p in "tt typical" "ss_4p50v_85c worst" "ff_5p50v_m40c best"; do
  set -- $p
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$1.lib NETLIST=mult8_pnr.v SPEF=mult8_$2.spef \
    sta -no_splash -exit sta.tcl > sta_post_$1.rpt
done
```

| Coin / RC | Marge de setup bascule (ns) | Marge de hold bascule (ns) | Pire setup (ns) | Pire hold (ns) | C des fils (pF) |
|---|---|---|---|---|---|
{{rows:sta_post}}

Les fils coûtent {{wire_cost}} ns de marge de setup en TT. Dans le coin lent, le multiplieur fonctionnerait
encore jusqu'à environ {{fmax_ss}} MHz. Le chemin critique en TT, tel qu'OpenSTA le rapporte :

```text
{{out:sta_path}}
```

Comment le lire : chaque ligne est une broche du chemin. `Cap` est la charge vue par la broche qui commande
(entrées de cellules et fil, en pF), `Slew` le temps de transition à cet endroit, `Delay` le temps ajouté par
cette cellule ou ce fil et `Time` le total cumulé. Le chemin part de la broche d'horloge d'une bascule
(`CLK` → `Q`), traverse la logique du multiplieur et se termine sur la broche `D` d'une bascule de sortie. La
seconde partie donne l'instant où la donnée est requise : le front d'horloge suivant moins le temps de setup
de la bascule. Marge = instant requis − instant d'arrivée.

## 12. Une cellule au niveau transistor (ngspice)

`inv_delay.sp` simule INVX1 à partir de sa netlist extraite ETRI avec le modèle ETRI TT, en un point de la
table Liberty (transition d'entrée de {{inv_slew}} ns, charge de {{inv_load}} pF) :

```spice
{{file:inv_delay.sp}}
```

```bash
ngspice -b inv_delay.sp > inv_delay.log
```

| | ngspice (ns) | Liberty TT (ns) | Écart |
|---|---|---|---|
| délai de descente (tpHL) | {{tphl}} | {{lib_fall}} | {{d_fall}} |
| délai de montée (tpLH) | {{tplh}} | {{lib_rise}} | {{d_rise}} |

![Entrée et sortie d'INVX1 dans ngspice](figures/inv_delay.png)

Les délais sont mesurés entre les points à 50 % de l'entrée et de la sortie, comme dans le fichier Liberty. Les
modèles ETRI sont des cartes HSPICE avec ACM=2 ; ngspice ne connaît pas ACM, donc la netlist de schéma
`spice/etri05_12t.spice` donne explicitement les surfaces et périmètres de jonction, et les netlists extraites
contiennent déjà les capacités de jonction. `spice/tb/` contient un banc de test fonctionnel pour chaque
cellule (`ngspice -b tb_NAND2X1_pex.sp`).

## 13. Regarder les dessins (KLayout)

```bash
klayout -l ../../klayout/etri05.lyp mult8.gds
```

![KLayout avec le multiplieur routé : arbre des cellules à gauche, liste des couches avec leurs noms à droite](figures/gui_klayout.png)

La liste des couches à droite vient de `etri05.lyp` : cliquez sur une couche pour la masquer, affichez-en une
seule avec clic droit → « Show only selected ». L'arbre des cellules à gauche liste les cellules de la
bibliothèque placées dans le bloc. `klayout_view.py` produit les images de ce guide avec le module Python
KLayout (`python3 klayout_view.py`).

## 14. Dépannage

| Problème | Solution |
|---|---|
| la messagerie refuse le zip | Gmail et d'autres bloquent les fichiers `.lib` même dans un zip ; partagez le zip par un lien de fichier |
| `netgen` ne trouve pas `libtcl` | ajoutez le dossier de la bibliothèque Tcl à `LD_LIBRARY_PATH` |
| `sta: command not found` | OpenSTA est souvent absent des paquets ; compilez-le depuis les sources et définissez `STA` |
| OpenSTA signale une erreur de syntaxe dans une netlist Yosys | gardez `splitnets` et `opt_clean -purge` avant `write_verilog` (chapitre 5) |
| magic affiche une cellule noire | la couche de contour est dessinée par-dessus : `see no boundary` |
| magic ne trouve pas une cellule | lancez-le avec `-rcfile ../../magic/etri05.magicrc` |
| ngspice avertit au sujet de `acm` | normal : les cartes sont HSPICE ACM=2 ; utilisez les netlists du paquet comme indiqué |
| écart LVS du bloc sur les capacités de découplage ou sur des entrées permutées | utilisez `netgen_block.tcl` tel quel (chapitre 10.2) |
| la marge diffère entre deux outils | comparez d'abord les modèles de fils (aucun, SPEF, RC par couche) |

## Annexe A. Cellules

| Cellule | Fonction (Liberty) | Surface (µm²) |
|---|---|---|
{{rows:celllist}}

## Annexe B. Sortie de run.sh

```text
{{out:run_log}}
```

## Annexe C. Fichiers de l'exemple

Tous les fichiers sources de l'exemple figurent dans ce guide. Les mêmes fichiers, classés par étape du flot, sont
dans le dépôt public sous `examples/mult8/` et sur chaque version publiée sous le nom
`ADLab_ETRI05_OpenFlow_guide_examples_v<version>.zip` (https://github.com/j1-nam-seoultech/ADLab-ETRI05-OpenFlow/releases). Dans votre paquet, ils sont déjà réunis dans
`examples/mult8/` ; `install.sh <dossier du paquet>` y copie les fichiers du zip (il remplit la pente et la charge
de `inv_delay.sp` à partir de votre Liberty TT).

| Dossier | Fichiers | Chapitre |
|---|---|---|
| `rtl/` | `mult8.v`, `tb_mult8.v` | 3, 4 |
| `constraints/` | `mult8.sdc` | 7.1 |
| `synthesis/` | `synth.tcl` | 5 |
| `simulation/` | `gate_sim.ys`, `vcd_compare.py`, `inv_delay.sp` | 6, 12 |
| `timing/` | `sta.tcl` | 7, 11 |
| `pnr/` | `pnr.tcl`, `fix_via_stack.py`, `def2gds.py`, `def2spef.py` | 8 |
| `verification/` | `magic_nand2.tcl`, `magic_block.tcl`, `verilog2spice.py`, `netgen_block.tcl` | 9, 10 |
| `view/` | `klayout_view.py` | 13 |
| `.` | `run.sh`, `install.sh` | 1.2 |
