-- Modèle de données cible de la plateforme AER — PostgreSQL 14 ou plus, sans extension.
-- Proposition : rien ici n'est utilisé par l'application en ligne. Essai : architecture/essai_schema.py
-- Principes : une information n'est saisie qu'à un endroit ; ce qui change dans le temps porte une période ;
-- les noms des personnes sont isolés dans le schéma « prive » ; chaque chiffre publié garde ses sources.

CREATE SCHEMA ref; CREATE SCHEMA rh; CREATE SCHEMA commerce; CREATE SCHEMA ops;
CREATE SCHEMA finance; CREATE SCHEMA qualite; CREATE SCHEMA prive; CREATE SCHEMA securite;

-- ============================================================ qualité : imports, rejets
CREATE TABLE qualite.import (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  domaine text NOT NULL, fichier text NOT NULL, empreinte char(64) NOT NULL,
  recu_le timestamptz NOT NULL DEFAULT now(), recu_par text NOT NULL,
  arrete_au date,                                   -- date à laquelle les données sont vraies, et non celle du dépôt
  lignes_lues int NOT NULL CHECK (lignes_lues >= 0), lignes_rejetees int NOT NULL DEFAULT 0 CHECK (lignes_rejetees BETWEEN 0 AND lignes_lues),
  UNIQUE (domaine, empreinte));                     -- le même fichier ne peut pas être compté deux fois
CREATE TABLE qualite.rejet (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  import_id bigint NOT NULL REFERENCES qualite.import, ligne int, motif text NOT NULL, contenu jsonb NOT NULL, traite_le timestamptz);

-- ============================================================ référentiel
CREATE TABLE ref.region (id int PRIMARY KEY, nom text NOT NULL UNIQUE);
CREATE TABLE ref.departement (id int PRIMARY KEY, region_id int NOT NULL REFERENCES ref.region, nom text NOT NULL, UNIQUE (region_id, nom));
CREATE TABLE ref.arrondissement (id int PRIMARY KEY, departement_id int NOT NULL REFERENCES ref.departement, nom text NOT NULL, UNIQUE (departement_id, nom));
CREATE TABLE ref.orthographe (                      -- variantes validées ; « Sa'a » et « Soa » restent deux lieux distincts
  niveau text NOT NULL CHECK (niveau IN ('departement', 'arrondissement')), lieu_id int NOT NULL, variante text NOT NULL,
  valide_par text NOT NULL, PRIMARY KEY (niveau, lieu_id, variante));
CREATE TABLE ref.site (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  phase smallint NOT NULL CHECK (phase BETWEEN 1 AND 9), numero int NOT NULL CHECK (numero > 0), tranche smallint,
  nom text NOT NULL, arrondissement_id int NOT NULL REFERENCES ref.arrondissement,
  puissance_kwc numeric(8,2) NOT NULL CHECK (puissance_kwc > 0),
  latitude numeric(9,6) CHECK (latitude BETWEEN 1.6 AND 13.1), longitude numeric(9,6) CHECK (longitude BETWEEN 8.4 AND 16.3),
  import_id bigint REFERENCES qualite.import, UNIQUE (phase, numero));
CREATE TABLE ref.antenne (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, nom text NOT NULL UNIQUE, siege text);
CREATE TABLE ref.decoupage (                        -- une version du découpage en antennes
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, periode daterange NOT NULL CHECK (NOT isempty(periode)),
  motif text NOT NULL CHECK (btrim(motif) <> ''), publie_par text NOT NULL, publie_le timestamptz NOT NULL DEFAULT now(),
  EXCLUDE USING gist (periode WITH &&));            -- un seul découpage en vigueur à une date donnée
CREATE TABLE ref.decoupage_site (
  decoupage_id int NOT NULL REFERENCES ref.decoupage, site_id int NOT NULL REFERENCES ref.site, antenne_id int NOT NULL REFERENCES ref.antenne,
  PRIMARY KEY (decoupage_id, site_id));             -- un site, une antenne
CREATE INDEX ON ref.decoupage_site (antenne_id);
CREATE FUNCTION ref.antenne_des_sites(jour date) RETURNS TABLE (site_id int, antenne_id int) LANGUAGE sql STABLE AS
  $$ SELECT ds.site_id, ds.antenne_id FROM ref.decoupage d JOIN ref.decoupage_site ds ON ds.decoupage_id = d.id WHERE d.periode @> jour $$;

-- ============================================================ personnel
CREATE TABLE rh.agent (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, matricule text UNIQUE, profil text NOT NULL, actif boolean NOT NULL DEFAULT true);
CREATE TABLE prive.agent (agent_id int PRIMARY KEY REFERENCES rh.agent ON DELETE CASCADE, nom text NOT NULL, prenom text, telephone text);
CREATE TABLE rh.equipe (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, nom text NOT NULL UNIQUE);
CREATE TABLE rh.equipe_antenne (
  equipe_id int NOT NULL REFERENCES rh.equipe, antenne_id int NOT NULL REFERENCES ref.antenne, periode daterange NOT NULL CHECK (NOT isempty(periode)),
  PRIMARY KEY (equipe_id, periode), EXCLUDE USING gist (int4range(equipe_id, equipe_id, '[]') WITH &&, periode WITH &&));
CREATE TABLE rh.poste (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, type text NOT NULL CHECK (type IN ('Chef d''antenne', 'Ingénieur', 'Technicien 1', 'Technicien 2', 'Chauffeur')),
  equipe_id int REFERENCES rh.equipe, antenne_id int REFERENCES ref.antenne,
  CHECK ((type = 'Chef d''antenne') = (antenne_id IS NOT NULL) AND (type = 'Chef d''antenne') = (equipe_id IS NULL)),  -- le chef ne fait pas partie d'une équipe
  UNIQUE (equipe_id, type), UNIQUE (antenne_id, type));
CREATE TABLE rh.affectation (
  poste_id int NOT NULL REFERENCES rh.poste, agent_id int NOT NULL REFERENCES rh.agent, periode daterange NOT NULL CHECK (NOT isempty(periode)),
  decide_par text NOT NULL, PRIMARY KEY (poste_id, periode),
  EXCLUDE USING gist (int4range(agent_id, agent_id, '[]') WITH &&, periode WITH &&),   -- un agent, un seul poste à la fois
  EXCLUDE USING gist (int4range(poste_id, poste_id, '[]') WITH &&, periode WITH &&));  -- un poste, un seul titulaire à la fois

-- ============================================================ compteurs, abonnés, recettes
CREATE TABLE commerce.abonne (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, numero_client text NOT NULL UNIQUE, categorie text);
CREATE TABLE prive.abonne (abonne_id bigint PRIMARY KEY REFERENCES commerce.abonne ON DELETE CASCADE, nom text, telephone text, adresse_saisie text);
CREATE TABLE commerce.compteur (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, numero text UNIQUE,   -- vide si inconnu : la ligne est alors un point à corriger
  modele text, etat text NOT NULL DEFAULT 'Enregistré' CHECK (etat IN ('Enregistré', 'Posé', 'En service', 'En panne', 'Retiré')),
  abonne_id bigint REFERENCES commerce.abonne, import_id bigint REFERENCES qualite.import);
CREATE TABLE commerce.rattachement (                -- à quel site est le compteur, depuis quand, et avec quelle certitude
  compteur_id bigint NOT NULL REFERENCES commerce.compteur, site_id int NOT NULL REFERENCES ref.site, periode daterange NOT NULL CHECK (NOT isempty(periode)),
  regle text NOT NULL, certitude text NOT NULL CHECK (certitude IN ('Validé', 'Automatique', 'Proposé')), PRIMARY KEY (compteur_id, periode),
  EXCLUDE USING gist (int8range(compteur_id, compteur_id, '[]') WITH &&, periode WITH &&));
CREATE INDEX ON commerce.rattachement (site_id);
CREATE TABLE commerce.recharge_mensuelle (
  mois date PRIMARY KEY CHECK (extract(day FROM mois) = 1), clients int CHECK (clients >= 0), energie_kwh numeric(14,2) CHECK (energie_kwh >= 0),
  recettes_fcfa numeric(16,0) NOT NULL CHECK (recettes_fcfa >= 0), douteux_motif text, import_id bigint REFERENCES qualite.import,
  CHECK (clients IS DISTINCT FROM energie_kwh OR douteux_motif IS NOT NULL));  -- l'erreur de novembre 2026 doit être signalée pour être acceptée
CREATE TABLE commerce.vente (                       -- une ligne par achat d'énergie : c'est elle qui donnera les recettes réelles par site et par phase
  id bigint GENERATED ALWAYS AS IDENTITY, vendue_le timestamptz NOT NULL, reference text NOT NULL, compteur_id bigint NOT NULL REFERENCES commerce.compteur,
  montant_fcfa numeric(12,0) NOT NULL CHECK (montant_fcfa >= 0), energie_kwh numeric(12,3), import_id bigint REFERENCES qualite.import,
  PRIMARY KEY (id, vendue_le), UNIQUE (reference, vendue_le)) PARTITION BY RANGE (vendue_le);
CREATE TABLE commerce.vente_2026 PARTITION OF commerce.vente FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
CREATE TABLE commerce.vente_2027 PARTITION OF commerce.vente FOR VALUES FROM ('2027-01-01') TO ('2028-01-01');
CREATE INDEX ON commerce.vente (compteur_id, vendue_le);

-- ============================================================ exploitation et maintenance
CREATE TABLE ops.equipement (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, site_id int NOT NULL REFERENCES ref.site, type text NOT NULL, marque text, numero_serie text,
  mis_en_service date, retire_le date, CHECK (retire_le >= mis_en_service), UNIQUE (marque, numero_serie));
CREATE TABLE ops.intervention (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),    -- créé sur le téléphone, sans connexion, sans risque de collision
  site_id int NOT NULL REFERENCES ref.site, equipement_id int REFERENCES ops.equipement, equipe_id int REFERENCES rh.equipe,
  type text NOT NULL CHECK (type IN ('Corrective', 'Préventive', 'Visite')), description text NOT NULL,
  statut text NOT NULL CHECK (statut IN ('Demandée', 'Affectée', 'En cours', 'Clôturée', 'Annulée')),
  arret_centrale boolean NOT NULL DEFAULT false, constatee_le timestamptz NOT NULL, terminee_le timestamptz, remise_en_service_le timestamptz,
  saisie_le timestamptz NOT NULL, recue_le timestamptz NOT NULL DEFAULT now(), version int NOT NULL DEFAULT 1,
  CHECK (terminee_le >= constatee_le), CHECK (remise_en_service_le >= constatee_le),
  CHECK (statut <> 'Clôturée' OR terminee_le IS NOT NULL), CHECK (statut NOT IN ('Affectée', 'En cours') OR equipe_id IS NOT NULL));
CREATE INDEX ON ops.intervention (site_id, constatee_le);
CREATE TABLE ops.mesure (                           -- FusionSolar, NetEco ou fichiers des centrales
  site_id int NOT NULL REFERENCES ref.site, grandeur text NOT NULL, releve_le timestamptz NOT NULL, valeur double precision NOT NULL,
  origine text NOT NULL, import_id bigint REFERENCES qualite.import, PRIMARY KEY (site_id, grandeur, releve_le, origine)) PARTITION BY RANGE (releve_le);
CREATE TABLE ops.mesure_2026 PARTITION OF ops.mesure FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
CREATE TABLE ops.mesure_2027 PARTITION OF ops.mesure FOR VALUES FROM ('2027-01-01') TO ('2028-01-01');
CREATE TABLE ops.piece (code text PRIMARY KEY, designation text NOT NULL, unite text NOT NULL, stock_mini numeric NOT NULL DEFAULT 0);
CREATE TABLE ops.mouvement_stock (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), code text NOT NULL REFERENCES ops.piece, magasin text NOT NULL, fait_le timestamptz NOT NULL,
  quantite numeric NOT NULL CHECK (quantite <> 0), intervention_id uuid REFERENCES ops.intervention, auteur text NOT NULL);

-- ============================================================ finances
CREATE TABLE finance.ligne_budget (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, exercice int NOT NULL, code text NOT NULL, activite text NOT NULL,
  prevu_fcfa numeric(16,0) NOT NULL CHECK (prevu_fcfa >= 0), UNIQUE (exercice, code));
CREATE TABLE finance.depense (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, ligne_id int NOT NULL REFERENCES finance.ligne_budget, le date NOT NULL,
  montant_fcfa numeric(16,0) NOT NULL CHECK (montant_fcfa > 0), piece text NOT NULL, intervention_id uuid REFERENCES ops.intervention);

-- ============================================================ chiffres publiés : statut, sources, audit
CREATE TABLE qualite.indicateur (code text PRIMARY KEY, libelle text NOT NULL, unite text NOT NULL, proprietaire text NOT NULL, methode text NOT NULL);
CREATE TABLE qualite.valeur (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, code text NOT NULL REFERENCES qualite.indicateur, perimetre text NOT NULL DEFAULT 'National',
  periode daterange NOT NULL, valeur numeric NOT NULL, statut text NOT NULL CHECK (statut IN ('Mesuré', 'Estimé', 'Simulé')),
  hypotheses text, calcule_le timestamptz NOT NULL DEFAULT now(),
  CHECK (statut = 'Mesuré' OR btrim(coalesce(hypotheses, '')) <> ''));          -- un chiffre estimé ou simulé doit dire ses hypothèses
CREATE TABLE qualite.valeur_source (valeur_id bigint NOT NULL REFERENCES qualite.valeur, import_id bigint NOT NULL REFERENCES qualite.import, PRIMARY KEY (valeur_id, import_id));
CREATE TABLE qualite.audit (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, valeur_id bigint NOT NULL REFERENCES qualite.valeur, par text NOT NULL,
  le timestamptz NOT NULL DEFAULT now(), reference text NOT NULL CHECK (btrim(reference) <> ''), conforme boolean NOT NULL);

-- ============================================================ journal en ajout seul
CREATE TABLE securite.journal (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, le timestamptz NOT NULL DEFAULT now(), qui text NOT NULL, action text NOT NULL,
  objet text NOT NULL, objet_id text, avant jsonb, apres jsonb);
CREATE FUNCTION securite.refuser() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'le journal ne se modifie pas et ne s''efface pas'; END $$;
CREATE TRIGGER journal_intact BEFORE UPDATE OR DELETE ON securite.journal FOR EACH ROW EXECUTE FUNCTION securite.refuser();
CREATE TRIGGER journal_non_vide BEFORE TRUNCATE ON securite.journal FOR EACH STATEMENT EXECUTE FUNCTION securite.refuser();

-- Vues sans aucun nom de personne : ce que les tableaux de bord ont le droit de lire
CREATE VIEW ref.v_site AS
  SELECT s.*, a.nom AS arrondissement, d.nom AS departement, r.nom AS region, an.nom AS antenne
  FROM ref.site s JOIN ref.arrondissement a ON a.id = s.arrondissement_id JOIN ref.departement d ON d.id = a.departement_id JOIN ref.region r ON r.id = d.region_id
  LEFT JOIN ref.antenne_des_sites(current_date) x ON x.site_id = s.id LEFT JOIN ref.antenne an ON an.id = x.antenne_id;
CREATE VIEW commerce.v_compteurs_par_antenne AS
  SELECT coalesce(an.nom, 'Sans site') AS antenne, count(*) AS compteurs FROM commerce.compteur c
  LEFT JOIN commerce.rattachement ra ON ra.compteur_id = c.id AND ra.periode @> current_date AND ra.certitude <> 'Proposé'
  LEFT JOIN ref.antenne_des_sites(current_date) x ON x.site_id = ra.site_id LEFT JOIN ref.antenne an ON an.id = x.antenne_id GROUP BY 1;
