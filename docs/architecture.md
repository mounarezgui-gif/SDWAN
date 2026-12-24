# Architecture et plan d'adressage

    s1h -- [br-s1lan] -- s1r ==\
    s2h -- [br-s2lan] -- s2r ===> [br-wan1] et [br-wan2]  (tunnels VXLAN en maillage)

    Ryu (OpenFlow 1.3, tcp:6653) --> les 5 bridges OVS
    Agent SD-WAN ------------------> les routes des 3 routeurs
    s3h -- [br-s3lan] -- s3r ==/

| Site | Routeur / hôte | LAN | Passerelle / hôte | WAN1 | WAN2 |
|---|---|---|---|---|---|
| 1 | s1r / s1h | 10.1.0.0/24 | .1 / .10 | 172.16.1.1 | 172.16.2.1 |
| 2 | s2r / s2h | 10.2.0.0/24 | .1 / .10 | 172.16.1.2 | 172.16.2.2 |
| 3 | s3r / s3h | 10.3.0.0/24 | .1 / .10 | 172.16.1.3 | 172.16.2.3 |

## Tunnels VXLAN (UDP 4789, .1 = site de plus petit numéro)

| Liaison | VNI | Réseau | Interfaces |
|---|---|---|---|
| s1-s2 | 112 | 10.255.112.0/30 | vx1-s2 / vx1-s1 |
| s1-s2 | 212 | 10.255.212.0/30 | vx2-s2 / vx2-s1 |
| s1-s3 | 113 | 10.255.113.0/30 | vx1-s3 / vx1-s1 |
| s1-s3 | 213 | 10.255.213.0/30 | vx2-s3 / vx2-s1 |
| s2-s3 | 123 | 10.255.123.0/30 | vx1-s3 / vx1-s2 |
| s2-s3 | 223 | 10.255.223.0/30 | vx2-s3 / vx2-s2 |

Convention : `vx<WAN>-<site distant>`, VNI = WAN puis les deux sites.
`overlay: gre` dans la configuration remplace VXLAN par GRE.

## Choix de conception

- Un agent unique, dans le namespace racine, pilote les trois routeurs. Il modifie
  les deux extrémités d'une liaison pour garder un routage symétrique.
- La décision est prise par liaison : s1-s2 peut utiliser WAN2 pendant que s2-s3 reste sur WAN1.
- La latence mesurée est un RTT à travers le tunnel.
- Un basculement non vérifié est annulé.
- Ryu fait de la commutation L2 sur les bridges ; il ne choisit pas le WAN.
  Si Ryu s'arrête, les bridges restent en mode standalone.
- VXLAN sert de tunnel point à point routé (L3), sans extension L2 entre sites.
- FRRouting/OSPF n'est pas implémenté.
