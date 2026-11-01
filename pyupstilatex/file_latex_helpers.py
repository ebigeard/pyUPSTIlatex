from typing import Any, Dict, List, Optional, Tuple

import regex as re
import yaml

from .config import load_config
from .file_helpers import read_json_config


def parse_metadata_yaml(text: str) -> Tuple[Dict[str, Any], List[List[str]]]:
    """Extrait et parse le YAML des métadonnées d'un document UPSTI.

    Cherche le bloc YAML dans la zone délimitée par les marqueurs
    %### BEGIN metadonnees_yaml ### et %### END metadonnees_yaml ###.

    Paramètres
    ----------
    text : str
        Contenu complet du fichier LaTeX.

    Retourne
    --------
    tuple[Dict[str, Any], List[List[str]]]
        Tuple contenant :
        - data : Dictionnaire Python des métadonnées parsées
        - errors : Liste de messages d'erreur [message, flag]

    Notes
    -----
    Les tabulations sont converties en 4 espaces avant le parsing.
    Les commentaires YAML en fin de ligne (# ...) sont supprimés.
    """
    errors: List[List[str]] = []

    block = read_tex_zone(text, "metadonnees_yaml", remove_comment_char=True)
    if not block:
        return {}, errors

    # Prétraiter le bloc YAML : remplacer les tabulations et supprimer
    # les commentaires en fin de ligne (hors chaînes entre guillemets)
    def _strip_yaml_inline_comments(s: str) -> str:
        out_lines: List[str] = []
        for line in s.splitlines():
            buf: List[str] = []
            in_single = False
            in_double = False
            i = 0
            while i < len(line):
                ch = line[i]
                if ch == "'" and not in_double:
                    in_single = not in_single
                    buf.append(ch)
                elif ch == '"' and not in_single:
                    in_double = not in_double
                    buf.append(ch)
                elif ch == "#" and not in_single and not in_double:
                    # début d'un commentaire en fin de ligne -> arrêter
                    break
                else:
                    buf.append(ch)
                i += 1
            out_lines.append(''.join(buf).rstrip())
        return "\n".join(out_lines)

    # Convertir tabulations en espaces (YAML interdit les tabs pour l'indentation)
    block = block.expandtabs(4)
    block_clean = _strip_yaml_inline_comments(block)

    try:
        data = yaml.safe_load(block_clean) or {}
        if not isinstance(data, dict):
            errors.append(
                [
                    "Le bloc YAML (front matter) n’est pas une structure de "
                    "type dictionnaire.",
                    "fatal_error",
                ]
            )
            data = {}
    except yaml.YAMLError as e:
        errors.append([f"Erreur de lecture des métadonnées YAML: {e}", "fatal_error"])
        data = {}

    return data, errors


def parse_metadata_tex(
    text: str, tex_names: Optional[List[str]] = None
) -> Tuple[Dict[str, Any], List[List[str]]]:
    """Extrait les commandes TeX de configuration d'un document UPSTI.

    Parse les commandes LaTeX standard du package UPSTI_Document pour
    extraire les métadonnées du document.

    Paramètres
    ----------
    text : str
        Contenu complet du fichier LaTeX.
    tex_names : List[str], optional
        Liste de noms de commandes TeX à extraire spécifiquement.
        Si None, extrait toutes les métadonnées configurées.

    Retourne
    --------
    tuple[Dict[str, Any], List[List[str]]]
        Tuple contenant :
        - result : Dictionnaire des métadonnées extraites
        - errors : Liste de messages [message, flag]

    Notes
    -----
    Gère des types spéciaux comme les compétences, programmes,
    et les valeurs relationnelles avec id_upsti_document.
    """
    cfg, cfg_errors = read_json_config()
    if cfg is None:
        return None, cfg_errors

    cfg_meta = cfg.get("metadonnee") or {}

    result: Dict[str, Any] = {}
    errors: List[List[str]] = []

    def _resolve_rel_value(section_key: str, raw: Any, tex_key: str) -> Optional[str]:
        """
        Résout la valeur relationnelle en renvoyant la clé du mapping
        cfg[section_key].
        """
        mapping = cfg.get(section_key) or {}
        if not isinstance(mapping, dict):
            return str(raw), False

        # Déjà une clé existante
        if str(raw) in mapping:
            return str(raw), True

        # Essayer via id_upsti_document (numérique)
        try:
            raw_int = int(str(raw).strip())
        except Exception:
            raw_int = None

        for k, obj in mapping.items():
            if not isinstance(obj, dict):
                continue
            if raw_int is not None and obj.get("id_upsti_document") == raw_int:
                return k, True

        return f"\\{tex_key} = {raw}", False

    # Parcours des métadonnées
    for key, m in cfg_meta.items():
        params = m.get("parametres", {})
        tex_key = params.get("tex_key")

        if not tex_key:
            continue

        tex_type = params.get("tex_type", "command_declaration")

        if tex_type == "command_declaration":
            parsed = find_tex_entity(text, tex_key, kind="command_declaration")
            if not parsed:
                continue

            valeur = parsed.get("value")

            if "bool" in params.get("accepted_types", []):
                if str(valeur).strip() in ("1", "true", "True", "yes", "on"):
                    valeur = True
                else:
                    valeur = None

            if params.get("join_key"):
                custom_tex_keys = params.get("custom_tex_keys")

                if custom_tex_keys and valeur == "0":
                    is_str = params.get("custom_type_from_tex") == "str"
                    valeur = "" if is_str else {}
                    missing_custom_fields: list[str] = []

                    for custom_tex_key in custom_tex_keys:
                        parsed_custom = find_tex_entity(
                            text, custom_tex_key["tex_key"], kind="command_declaration"
                        )
                        tmp_valeur = (
                            parsed_custom.get("value") if parsed_custom else None
                        )

                        if tmp_valeur is None:
                            missing_custom_fields.append(custom_tex_key["tex_key"])

                        if is_str:
                            valeur = tmp_valeur
                        else:
                            valeur[custom_tex_key["champ"]] = tmp_valeur

                    if missing_custom_fields:
                        msg = (
                            f"{tex_key} est égal à 0 (valeur custom), "
                            f"mais il manque des valeurs pour : "
                            f"{', '.join(missing_custom_fields)}"
                        )
                        errors.append([msg, "warning"])

                else:
                    valeur_associated, join_ok = _resolve_rel_value(
                        key, valeur, tex_key
                    )

                    if valeur_associated is not None and join_ok:
                        valeur = valeur_associated
                    else:
                        msg = (
                            f"Valeur invalide pour {tex_key} ({parsed.get('value')}). "
                            "On va utiliser la valeur par défaut."
                        )
                        errors.append([msg, "warning"])
                        valeur = None

            if valeur is not None:
                result[key] = valeur

        elif tex_type == "package_option_programme":
            parsed = find_tex_entity(text, tex_key, kind="package_options")
            if not parsed:
                continue

            if "ancienProgramme" in parsed:
                result["programme"] = "2013"

            cfg_programmes = cfg.get("programme") or {}
            for prog_key, prog in cfg_programmes.items():
                if prog.get("code_upsti_document") in parsed:
                    result["programme"] = prog_key
                    break

        elif tex_type == "batch_competences":
            competences: List[str] = []

            # Parse de \UPSTIprogramme
            parsed = find_tex_entity(text, "UPSTIprogramme", kind="command_declaration")
            if parsed and parsed.get("value"):
                matches = re.findall(r"\\UPSTIcomp[PS]\{([^}]+)\}", parsed["value"])
                competences.extend(m.strip() for m in matches if m.strip())

            # Parse de \UPSTIligneTableauCompetence
            parsed = find_tex_entity(
                text, "UPSTIligneTableauCompetence", kind="command"
            )

            for cmd in parsed or []:
                args = cmd.get("args") or []
                if args:
                    code = args[0].get("value", "").strip()
                    if code:
                        competences.append(code)

            competences = sorted(set(competences))
            if competences:
                result[key] = {"FILIERE_TO_FIND": competences}

        elif tex_type == "batch_biblio":
            parsed = find_tex_entity(text, "nocite", kind="command")
            if parsed:
                elements_biblio = [
                    arg.get("value", "").strip()
                    for cmd in parsed
                    for arg in (cmd.get("args") or [])
                    if arg.get("value", "").strip()
                ]
                if elements_biblio:
                    result[key] = elements_biblio

    # Cas particulier de la filière
    if "competences" in result:
        global_cfg = load_config()
        default_classe = global_cfg.meta.classe

        classe = result.get("classe", default_classe)
        filiere = None
        if isinstance(classe, dict):
            filiere = classe.get("filiere")
            if isinstance(filiere, str) and "[pyUl_ERREUR" in filiere:
                filiere = None
            classe = classe.get("nom", default_classe)

        cfg, cfg_errors = read_json_config()
        if cfg_errors:
            errors.extend(cfg_errors)
        cfg = cfg or {}
        classe_cfg = cfg.get("classe") or {}
        filiere_cfg = cfg.get("filiere") or {}

        default_filiere = classe_cfg.get(default_classe, {}).get("filiere")

        # Si filiere pas été trouvée dans le dict classe, la chercher dans classe_cfg
        if not filiere:
            filiere = (
                classe_cfg.get(classe, {}).get("filiere")
                or default_filiere
                or "Erreur filière inconnue"
            )

        # Déterminer le programme : soit depuis result["programme"],
        # soit le dernier programme de la filière
        programme = result.get("programme")
        if not programme:
            programme = filiere_cfg.get(filiere, {}).get("dernier_programme")

        comp = result["competences"]
        if "FILIERE_TO_FIND" in comp:
            codes_competences = comp.pop("FILIERE_TO_FIND")
            comp[filiere] = {programme: codes_competences}

    return result, errors


def read_tex_zone(
    text: str, zone_name: str, remove_comment_char: bool = False
) -> Optional[str]:
    """Lit le contenu d'une zone LaTeX délimitée.

    Cherche une zone délimitée par %### BEGIN <zone_name> ###
    et %### END <zone_name> ###.

    Paramètres
    ----------
    text : str
        Contenu complet du fichier LaTeX.
    zone_name : str
        Nom de la zone à extraire.
    remove_comment_char : bool, optional
        Si True, supprime le caractère '%' en début de chaque ligne
        (et l'espace suivant). Défaut : False.

    Retourne
    --------
    str, optional
        Contenu de la zone si trouvée, None sinon.

    Notes
    -----
    Les lignes BEGIN/END doivent correspondre exactement,
    avec éventuellement des espaces en fin de ligne.
    """
    pattern = (
        rf"^%### BEGIN {re.escape(zone_name)} ### *\r?\n"  # ligne BEGIN stricte
        r"(.*?)"  # contenu capturé
        rf"^%### END {re.escape(zone_name)} ### *$"  # ligne END stricte
    )
    match = re.search(pattern, text, flags=re.DOTALL | re.MULTILINE)
    if not match:
        return None

    content = match.group(1).rstrip("\n")

    if remove_comment_char:
        cleaned_lines = []
        for line in content.splitlines():
            # Supprime un seul '%' en début de ligne, et l'espace qui suit s'il existe
            cleaned_lines.append(re.sub(r"^% ?", "", line))
        return "\n".join(cleaned_lines).rstrip("\n")

    return content


def write_tex_zone(text: str, zone_name: str, zone_content: str) -> str:
    """
    Écrit du contenu dans une zone LaTeX délimitée.

    Deux cas possibles :
    1. Si la zone BEGIN/END existe déjà : remplace le contenu entre les balises
    2. Si la balise INSERT existe : la remplace par BEGIN + contenu + END

    Paramètres
    ----------
    text : str
        Le texte LaTeX complet à modifier
    zone_name : str
        Le nom de la zone (sans les marqueurs ### BEGIN/END/INSERT)
    zone_content : str
        Le contenu à insérer dans la zone

    Retourne
    --------
    str
        Le texte modifié avec le contenu inséré
    """
    # Pattern pour détecter une zone BEGIN/END existante
    begin_end_pattern = (
        rf"(^%### BEGIN {re.escape(zone_name)} ### *\r?\n)"  # groupe 1 : ligne BEGIN
        r"(.*?)"  # groupe 2 : ancien contenu (à remplacer)
        rf"(^%### END {re.escape(zone_name)} ### *$)"  # groupe 3 : ligne END
    )

    match = re.search(begin_end_pattern, text, flags=re.DOTALL | re.MULTILINE)

    if match:
        # Cas 1 : La zone BEGIN/END existe déjà
        # Utiliser une fonction de remplacement pour éviter les pb de backslashes
        def replacer(m):
            return f"{m.group(1)}{zone_content}\n{m.group(3)}"

        return re.sub(begin_end_pattern, replacer, text, flags=re.DOTALL | re.MULTILINE)

    # Cas 2 : Chercher une balise INSERT
    insert_pattern = rf"^%### INSERT {re.escape(zone_name)} ### *$"

    if re.search(insert_pattern, text, flags=re.MULTILINE):
        # Construire le bloc complet BEGIN + contenu + END avec fonction de remplacement
        def replacer(m):
            return (
                f"%### BEGIN {zone_name} ###\n"
                f"{zone_content}\n"
                f"%### END {zone_name} ###"
            )

        return re.sub(insert_pattern, replacer, text, flags=re.MULTILINE)

    # Si ni BEGIN/END ni INSERT n'existe, retourner le texte inchangé
    return text


def find_tex_entity(text: str, name: str, kind: str = "command_declaration"):
    """Recherche des entités LaTeX dans le texte.

    Paramètres
    ----------
    text : str
        Contenu LaTeX à analyser.
    name : str
        Nom de la commande ou du package à rechercher.
    kind : str, optional
        Type d'entité à rechercher. Défaut : "command_declaration".
        Options :
        - "command_declaration" : dernière déclaration de commande
        - "package_options" : options du dernier import de package
        - "command" : toutes les occurrences d'une commande

    Retourne
    --------
    dict | list | None
        - Pour "command_declaration" : dict ou None
        - Pour "package_options" : liste d'options
        - Pour "command" : liste de dicts (tous les appels)

    Raises
    ------
    ValueError
        Si le paramètre kind est invalide.
    """
    parsers = {
        "command_declaration": (parse_tex_command_declaration, "last"),
        "package_options": (parse_package_import, "last"),
        "command": (parse_tex_command, "all"),
    }

    if kind not in parsers:
        raise ValueError(f"Type de recherche inconnu: {kind}")

    parser, mode = parsers[kind]

    results = []
    for line in text.splitlines():
        parsed = parser(line)

        if parsed and parsed.get("name") == name:
            results.append(parsed)

    if mode == "last":
        if not results:
            return [] if kind == "package_options" else None
        last = results[-1]
        if kind == "package_options":
            return last.get("options", [])
        return last
    else:  # mode == "all"
        return results


def parse_tex_command(line: str) -> Optional[Dict[str, Any]]:
    """Parse une ligne TeX pour extraire un appel de commande.

    Paramètres
    ----------
    line : str
        Ligne LaTeX à analyser.

    Retourne
    --------
    dict, optional
        Dictionnaire contenant :
        - name : nom de la commande (sans backslash)
        - args : liste de dicts {"value": str, "required": True}
        - optional_args : liste de dicts {"value": str, "required": False}
        Retourne None si aucune commande trouvée ou ligne commentée.
    """
    stripped = line.lstrip()
    if stripped.startswith("%"):
        return None

    # Cherche une commande \Nom{...}{...}...
    m = re.match(r"\\(?P<name>[A-Za-z@]+)", stripped)
    if not m:
        return None

    name = m.group("name")
    args: List[Dict[str, Any]] = []
    optional_args: List[Dict[str, Any]] = []

    pos = m.end()
    while pos < len(stripped):
        if stripped[pos].isspace():
            pos += 1
            continue
        if stripped[pos] == "[":
            value, pos = _extract_bracketed_value(stripped, pos)
            optional_args.append({"value": value, "required": False})
            continue
        if stripped[pos] == '{':
            val = _extract_braced_value(stripped, pos)
            args.append({"value": val, "required": True})
            # avancer jusqu'à la fin du bloc
            depth = 0
            while pos < len(stripped):
                if stripped[pos] == '{':
                    depth += 1
                elif stripped[pos] == '}':
                    depth -= 1
                    if depth == 0:
                        pos += 1
                        break
                pos += 1
        else:
            break

    parsed = {"name": name, "args": args}
    if optional_args:
        parsed["optional_args"] = optional_args
    return parsed


def parse_tex_command_declaration(line: str) -> Optional[Dict[str, Any]]:
    """Parse une ligne TeX pour extraire une déclaration de commande.

    Gère les déclarations de type \\newcommand, \\renewcommand,
    \\def, \\gdef, \\edef, \\xdef et leurs variantes.

    Paramètres
    ----------
    line : str
        Ligne LaTeX à analyser.

    Retourne
    --------
    dict, optional
        Dictionnaire contenant :
        - decl : type de déclaration (def, gdef, newcommand, etc.)
        - name : nom de la commande (sans backslash)
        - value : corps de la commande
        - options : options éventuelles (str ou None)
        - args : nombre d'arguments attendus (int)
        - required : liste de bool (True=obligatoire, False=optionnel)
        Retourne None si aucune déclaration trouvée, ligne commentée,
        ou commande vide.
    """
    stripped = line.lstrip()
    if stripped.startswith("%"):
        return None

    # --- Cas newcommand / renewcommand (+ variantes x et *)
    pat_cmdx = re.compile(
        r"\\(?P<decl>(?:new|renew)commandx?\*?)\s*"
        r"\{\\(?P<name>[A-Za-z@]+)\}"
        r"(?:\[(?P<args>\d+)\])?"  # nb d’args
        r"(?:\[(?P<opt_spec>[^\]]*)\])?"  # spec optionnelle (newcommandx)
        r"\{"
    )
    m = pat_cmdx.search(line)
    if m:
        n = int(m.group("args")) if m.group("args") else 0
        flags = [True] * n
        opt_spec = m.group("opt_spec")
        if opt_spec and "commandx" in m.group("decl"):
            for item in opt_spec.split(","):
                item = item.strip()
                if not item:
                    continue
                k_match = re.match(r"(\d+)\s*=", item)
                if k_match:
                    k = int(k_match.group(1))
                    if 1 <= k <= n:
                        flags[k - 1] = False

        # reculer d’un caractère pour inclure la vraie accolade ouvrante
        value = _extract_braced_value(line, m.end() - 1)
        # Si la commande est déclarée mais vide (ex: \newcommand{...}{}),
        # considérer qu'il n'y a rien à extraire.
        if not value or not value.strip():
            return None

        return {
            "decl": m.group("decl"),
            "name": m.group("name"),
            "value": value,
            "options": opt_spec,
            "args": n,
            "required": flags,
        }

    # --- Cas def / gdef / edef / xdef
    pat_def = re.compile(
        r"\\(?P<decl>[egx]?def)\s*\\(?P<name>[A-Za-z@]+)" r"(?P<sig>(?:#\d+)*)\s*\{"
    )
    m = pat_def.search(line)
    if m:
        indices = re.findall(r"#(\d+)", m.group("sig") or "")
        n_args = int(max(indices)) if indices else 0
        flags = [True] * n_args
        value = _extract_braced_value(line, m.end() - 1)
        # Même comportement pour def/gdef/... : ignorer si corps vide
        if not value or not value.strip():
            return None

        return {
            "decl": m.group("decl"),
            "name": m.group("name"),
            "value": value,
            "options": None,
            "args": n_args,
            "required": flags,
        }

    return None


def parse_package_import(line: str) -> Optional[Dict[str, Any]]:
    """Parse une ligne LaTeX pour détecter un import de package.

    Gère \\usepackage et \\RequirePackage avec leurs options.

    Paramètres
    ----------
    line : str
        Ligne LaTeX à analyser.

    Retourne
    --------
    dict, optional
        Dictionnaire contenant :
        - decl : 'usepackage' ou 'RequirePackage'
        - name : nom du package
        - options : liste des options
        Retourne None si aucun import trouvé ou ligne commentée.
    """
    if not line or line.lstrip().startswith("%"):
        return None

    # Regex: decl (usepackage|RequirePackage), options optional, {names}
    m = re.search(
        r"\\(?P<decl>usepackage|RequirePackage)\s*(?:\[(?P<opts>[^]]*)\])?\s*\{(?P<name>[^}]*)\}",
        line,
    )
    if not m:
        return None

    decl = m.group("decl")
    raw_opts = m.group("opts") or ""
    name = m.group("name").strip()

    opts = [t.strip() for t in raw_opts.split(",") if t.strip()]

    return {"decl": decl, "name": name, "options": opts}


def parse_package_imports(content: str) -> List[str]:
    r"""Retourne la liste des noms de packages importés.

    Paramètres
    ----------
    content : str
        Contenu LaTeX complet.

    Retourne
    --------
    List[str]
        Liste des noms de packages trouvés.

    Notes
    -----
    Gère :
    - Options : \\usepackage[optA,optB]{pkg}
    - Imports multiples : \\usepackage{pkgA,pkgB}
    - Chemins : \\usepackage{Dummy/Path/UPSTI_Document} -> UPSTI_Document
    """
    pat = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
    packages: List[str] = []
    for m in pat.findall(content):
        for raw in m.split(','):
            raw = raw.strip()
            if not raw:
                continue
            # Normaliser séparateurs de chemin
            base = raw.replace('/', '\\').split('\\')[-1]
            packages.append(base)
    return packages


def _extract_braced_value(s: str, start: int) -> str:
    """Extrait le contenu d'un bloc {...} en gérant les accolades imbriquées.

    Paramètres
    ----------
    s : str
        Chaîne à analyser.
    start : int
        Position de l'accolade ouvrante.

    Retourne
    --------
    str
        Contenu extrait (sans les accolades englobantes).
    """
    depth = 0
    value = []
    for i in range(start, len(s)):
        ch = s[i]
        if ch == '{':
            depth += 1
            if depth == 1:
                continue  # ne pas inclure la première {
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return ''.join(value)
        value.append(ch)
    return ''.join(value)  # si jamais mal équilibré


def _extract_bracketed_value(s: str, start: int) -> Tuple[str, int]:
    """Extrait le contenu d'un argument optionnel entre crochets."""
    depth = 0
    brace_depth = 0
    value = []
    for i in range(start, len(s)):
        ch = s[i]
        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth -= 1
        elif brace_depth == 0 and ch == "[":
            depth += 1
            if depth == 1:
                continue
        elif brace_depth == 0 and ch == "]":
            depth -= 1
            if depth == 0:
                return "".join(value), i + 1
        value.append(ch)
    return "".join(value), len(s)
