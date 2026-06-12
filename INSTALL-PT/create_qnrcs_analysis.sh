#!/usr/bin/env bash
#
# Cria (replica) a analise modelo MONARC a partir do modelo "Modelling CASES",
# chamando a API REST do Front Office -- ou seja, exatamente a logica do
# zm-core/zm-client (AnrService::createBasedOnModel). Nao escreve SQL. No fim
# adiciona a biblioteca da analise os objetos personalizados do modelo e
# instancia-os na arvore: Departamento de Capacitacao Tecnica e Organizacional
# > Fornecedor X > Cloud.
#
# Sem configuracao: idioma pt, login de admin por omissao, TLS ignorado. O
# endereco e descoberto no apache2, identificando o bloco <VirtualHost> cuja
# pasta (DocumentRoot) e o Front Office -- isto e, cujo composer.json/package.json referem
# monarc/frontoffice (zm-client) e ng-client, e nao monarc/backoffice /
# ng-backoffice. Use --base-url para indicar o endereco manualmente.
#
# Salvaguarda: so corre se NAO existir nenhuma analise no sistema. A contagem e
# feita na BD das analises (ligacao "orm_cli"), com as credenciais de
# config/autoload/local.php. Se ja existir alguma analise, aborta com erro.
#
# Requisitos: curl, jq, php.

set -euo pipefail

# --- Constantes -------------------------------------------------------------
readonly LOGIN="${MONARC_LOGIN:-admin@admin.localhost}"
readonly PASSWORD="${MONARC_PASSWORD:-admin}"
readonly MODEL_LABEL="Modelling CASES"
readonly ANR_LABEL="QNRCS – Análise Modelo"
readonly LANGUAGE=1                  # 1 = pt
readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly APP_ROOT="$(dirname "$SCRIPT_DIR")"
readonly LOCAL_CONFIG="$APP_ROOT/config/autoload/local.php"

BASE_URL="${MONARC_URL:-}"           # se vazio, e descoberto no apache2
TOKEN=""

erro() { echo "erro: $*" >&2; exit 1; }

# Verifica se uma pasta de aplicacao contem o MONARC Front Office, pelos
# componentes referenciados no composer.json/package.json. Aceita tambem que a
# pasta seja .../public (sobe um nivel para encontrar os ficheiros).
#   FO -> monarc/frontoffice (zm-client) + ng-client   (monarc/core e ng-anr sao partilhados)
#   BO -> monarc/backoffice / ng-backoffice            (rejeitado)
eh_front_office_dir() {
    local dir="$1"
    [[ -f "$dir/composer.json" ]] || dir="$(dirname "$dir")"
    local cj="$dir/composer.json" pj="$dir/package.json"
    [[ -f "$cj" && -f "$pj" ]] || return 1
    grep -qiE 'monarc/backoffice|ng[-_]backoffice' "$cj" "$pj" && return 1
    grep -qiE 'monarc/frontoffice' "$cj" || return 1
    grep -qiE 'ng[-_]client'       "$pj" || return 1
    return 0
}

# Descobre o endereco do Front Office no apache2: percorre cada bloco
# <VirtualHost>, associa o(s) ServerName/ServerAlias ao DocumentRoot desse bloco,
# e fica com aqueles cuja pasta e o Front Office (eh_front_office_dir). O esquema
# (http/https) e deduzido da porta do VirtualHost (:443) ou de "SSLEngine on".
# Prefere, por ordem: host com "monarc", qualquer outro host real, e por fim
# "localhost".
detetar_base_url() {
    local ficheiros blocos raiz esquema nomes candidatos linha n
    mapfile -t ficheiros < <(find /etc/apache2 -type f 2>/dev/null) || true
    [[ ${#ficheiros[@]} -gt 0 ]] || return 1

    # Um registo "DocumentRoot<TAB>esquema<TAB>nomes" por bloco <VirtualHost>.
    blocos="$(awk '
        { sub(/#.*/, "", $0) }
        tolower($0) ~ /<virtualhost[ \t>]/ {
            invh = 1; nomes = ""; raiz = ""; esquema = "http"; ssl = 0
            tag = $0; sub(/>.*/, "", tag)
            if (tag ~ /:443/) esquema = "https"
            next
        }
        tolower($0) ~ /<\/virtualhost>/ {
            if (invh && raiz != "") { if (ssl) esquema = "https"; print raiz "\t" esquema "\t" nomes }
            invh = 0; next
        }
        invh {
            d = tolower($1)
            if (d == "servername")        nomes = nomes " " $2
            else if (d == "serveralias")  { for (j = 2; j <= NF; j++) nomes = nomes " " $j }
            else if (d == "documentroot") { r = $2; gsub(/"/, "", r); raiz = r }
            else if (d == "sslengine" && tolower($2) == "on") ssl = 1
        }
    ' "${ficheiros[@]}" 2>/dev/null)"

    # Para cada bloco cuja pasta servida e o Front Office, guarda "esquema nome".
    candidatos=""
    while IFS=$'\t' read -r raiz esquema nomes; do
        [[ -n "$raiz" ]] && eh_front_office_dir "$raiz" || continue
        for n in $nomes; do
            [[ "$n" == "_" ]] && continue
            candidatos+="$esquema $n"$'\n'
        done
    done <<<"$blocos"
    candidatos="$(grep -vE '^[[:space:]]*$' <<<"$candidatos" || true)"
    [[ -n "$candidatos" ]] || return 1

    linha="$(grep -viE ' localhost$' <<<"$candidatos" | grep -i monarc | head -n1)"   # 1) host com "monarc"
    [[ -z "$linha" ]] && linha="$(grep -viE ' localhost$' <<<"$candidatos" | head -n1)" # 2) qualquer host real
    [[ -z "$linha" ]] && linha="$(grep -iE  ' localhost$' <<<"$candidatos" | head -n1)" # 3) localhost
    [[ -n "$linha" ]] && echo "${linha%% *}://${linha#* }"
}

# pedir_api METODO CAMINHO [corpo-json] -> imprime o corpo; falha se HTTP != 2xx.
pedir_api() {
    local metodo="$1" caminho="$2" corpo="${3:-}"
    local args=(--silent --show-error --insecure -w $'\n%{http_code}'
                -X "$metodo" -H 'Content-Type: application/json')
    [[ -n "$TOKEN" ]] && args+=(-H "token: $TOKEN")
    [[ -n "$corpo" ]] && args+=(--data "$corpo")

    local resposta codigo
    resposta="$(curl "${args[@]}" "${BASE_URL}${caminho}")" || erro "falha no pedido $metodo $caminho"
    codigo="${resposta##*$'\n'}"
    corpo="${resposta%$'\n'*}"
    [[ "$codigo" == 2* ]] || erro "$metodo $caminho -> HTTP $codigo"$'\n'"${corpo:0:800}"
    printf '%s' "$corpo"
}

# --- Argumentos (apenas --base-url e --help) --------------------------------
while [[ $# -gt 0 ]]; do
    case "$1" in
        --base-url) BASE_URL="$2"; shift 2 ;;
        -h|--help)  sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '/^set -euo/d; s/^#\{0,1\} \{0,1\}//'; exit 0 ;;
        *)          erro "argumento desconhecido: $1 (apenas --base-url e suportado)" ;;
    esac
done

# --- Validacoes -------------------------------------------------------------
command -v curl >/dev/null 2>&1 || erro "curl e necessario"
command -v jq   >/dev/null 2>&1 || erro "jq e necessario"
command -v php  >/dev/null 2>&1 || erro "php e necessario"
[[ -f "$LOCAL_CONFIG" ]] || erro "config nao encontrada: $LOCAL_CONFIG"

# Confirma que o proprio diretorio do script e o Front Office (e nao o BO).
eh_front_office_dir "$APP_ROOT" || erro "este diretorio nao e o MONARC Front Office; execute a partir do Front Office."

# Endereco: indicado em --base-url, ou descoberto no apache2.
if [[ -z "$BASE_URL" ]]; then
    BASE_URL="$(detetar_base_url || true)"
    [[ -n "$BASE_URL" ]] || erro "nao foi possivel descobrir o endereco do Front Office no apache2; indique --base-url"
    echo "Endereco descoberto: $BASE_URL"
fi
BASE_URL="${BASE_URL%/}"

# --- 0. Salvaguarda: sistema sem analises -----------------------------------
echo "A verificar o numero de analises..."
n_analises="$(cd "$APP_ROOT" && php -r '
    $cfg = require $argv[1];
    $p = $cfg["doctrine"]["connection"]["orm_cli"]["params"] ?? null;
    if (!$p) { fwrite(STDERR, "ligacao orm_cli ausente em local.php\n"); exit(2); }
    $dsn = sprintf("mysql:host=%s;port=%d;dbname=%s", $p["host"], $p["port"] ?? 3306, $p["dbname"]);
    $pdo = new PDO($dsn, $p["user"], $p["password"], [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    echo (int) $pdo->query("SELECT COUNT(*) FROM anrs")->fetchColumn();
' "$LOCAL_CONFIG")" || erro "nao foi possivel contar as analises (ver orm_cli em local.php)"

[[ "$n_analises" =~ ^[0-9]+$ ]] || erro "contagem invalida: '$n_analises'"
[[ "$n_analises" -eq 1 ]] || erro "ja existem $n_analises analise(s); o script so corre num sistema sem analises."
echo "  -> 0 analises. OK."

# --- 1. Autenticacao --------------------------------------------------------
echo "A autenticar como $LOGIN ..."
TOKEN="$(pedir_api POST /auth "$(jq -n --arg l "$LOGIN" --arg p "$PASSWORD" '{login: $l, password: $p}')" \
    | jq -r '.token // empty')"
[[ -n "$TOKEN" ]] || erro "a autenticacao nao devolveu token"

# --- 2. Resolver o modelo "Modelling CASES" ---------------------------------
echo "A resolver o modelo \"$MODEL_LABEL\" ..."
modelos="$(pedir_api GET /api/models)"
model_id="$(jq -r --arg L "$MODEL_LABEL" '
    .models[]
    | select([.label1, .label2, .label3, .label4]
             | map(select(. != null) | ascii_downcase)
             | index($L | ascii_downcase) != null)
    | .id' <<<"$modelos")"
n_modelos="$(grep -c . <<<"$model_id" || true)"
[[ "$n_modelos" -eq 1 ]] || erro "esperava 1 modelo \"$MODEL_LABEL\", encontrei $n_modelos."
echo "  -> id $model_id"

# --- 3. Criar a analise a partir do modelo ----------------------------------
echo "A criar \"$ANR_LABEL\" a partir do modelo $model_id (clona toda a base de conhecimento; pode demorar)..."
anr_id="$(pedir_api POST /api/client-anr \
    "$(jq -n --arg label "$ANR_LABEL" --argjson model "$model_id" --argjson lang "$LANGUAGE" \
        '{"label": $label, "model": $model, "language": $lang, "description": ""}')" \
    | jq -r '.id // empty')"
[[ -n "$anr_id" ]] || erro "a criacao da analise nao devolveu id"
echo "  -> analise criada com id $anr_id"

# --- 4. Objetos de biblioteca personalizados --------------------------------
# Objetos que foram adicionados manualmente ao modelo, recriados aqui para
# ficarem disponiveis na biblioteca da nova analise. A categoria e resolvida
# pelo label (os ids diferem entre analises); o asset e o uuid sao herdados do
# modelo e por isso estaveis. A seguir (seccao 5) sao instanciados na arvore.
echo "A adicionar objetos de biblioteca personalizados..."
categorias="$(pedir_api GET "/api/client-anr/$anr_id/objects-categories")"

# id_categoria LABEL -> id da categoria (procura recursiva na arvore de categorias)
id_categoria() {
    jq -r --arg L "$1" '[.. | objects | select(.label1? == $L) | .id] | .[0] // empty' <<<"$categorias"
}

# criar_objeto UUID NOME ASSET_UUID CATEGORIA_LABEL
criar_objeto() {
    local uuid="$1" nome="$2" asset="$3" cat_label="$4" cat_id
    cat_id="$(id_categoria "$cat_label")"
    [[ -n "$cat_id" ]] || erro "categoria \"$cat_label\" nao encontrada na analise $anr_id."
    pedir_api POST "/api/client-anr/$anr_id/objects" \
        "$(jq -n --arg u "$uuid" --arg a "$asset" --argjson c "$cat_id" --arg n "$nome" \
            '{uuid: $u, asset: $a, category: $c, scope: 1, label1: $n, name1: $n}')" >/dev/null
    echo "  + $nome"
}

criar_objeto 5e55cb1a-4ee0-4099-82e3-f748581290b4 "Fornecedor X" \
    d2023d64-44d1-11e9-a78c-0800277f0571 "Fundamentos"
criar_objeto 793d0321-71dc-428e-9fbf-a6c64179b14e "Departamento de Capacitação Técnica e Organizacional" \
    d2023d89-44d1-11e9-a78c-0800277f0571 "Organização"
criar_objeto ffebe130-1513-49f5-bc9d-6b610818274b "Cloud" \
    d2023e4b-44d1-11e9-a78c-0800277f0571 "Rede"

# --- 5. Arvore de instancias ------------------------------------------------
# Instancia os objetos na arvore pretendida:
#   Departamento de Capacitacao Tecnica e Organizacional > Fornecedor X > Cloud
# Ao instanciar, o MONARC gera automaticamente as consequencias e os riscos a
# partir dos AMV do asset, por isso nao e preciso inseri-los manualmente.
echo "A construir a arvore de instancias..."

# instanciar OBJ_UUID PARENT(id inteiro ou null) -> imprime o id da instancia
instanciar() {
    pedir_api POST "/api/client-anr/$anr_id/instances" \
        "$(jq -n --arg o "$1" --argjson p "$2" '{object: $o, parent: $p, position: null}')" \
        | jq -r '.id // empty'
}

i_dep="$(instanciar 793d0321-71dc-428e-9fbf-a6c64179b14e null)"
[[ -n "$i_dep" ]] || erro "falha ao instanciar \"Departamento de Capacitação Técnica e Organizacional\""
i_forn="$(instanciar 5e55cb1a-4ee0-4099-82e3-f748581290b4 "$i_dep")"
[[ -n "$i_forn" ]] || erro "falha ao instanciar \"Fornecedor X\""
i_cloud="$(instanciar ffebe130-1513-49f5-bc9d-6b610818274b "$i_forn")"
[[ -n "$i_cloud" ]] || erro "falha ao instanciar \"Cloud\""
echo "  arvore: Departamento ($i_dep) > Fornecedor X ($i_forn) > Cloud ($i_cloud)"

# --- 6. Partilhar a analise com todos os utilizadores (leitura e escrita) ----
# Cria uma entrada em users_anrs (rwd = 1 -> leitura + escrita) para cada
# utilizador que ainda nao tenha acesso a esta analise. O criador (admin) ja
# possui a sua entrada, criada pela API; o NOT EXISTS evita duplicados e torna
# o passo idempotente. A ligacao e a "orm_cli" de local.php, como na contagem.
echo "A partilhar a analise com todos os utilizadores (leitura e escrita)..."
n_partilhas="$(cd "$APP_ROOT" && php -r '
    $cfg = require $argv[1];
    $anr = (int) $argv[2];
    $p = $cfg["doctrine"]["connection"]["orm_cli"]["params"] ?? null;
    if (!$p) { fwrite(STDERR, "ligacao orm_cli ausente em local.php\n"); exit(2); }
    $dsn = sprintf("mysql:host=%s;port=%d;dbname=%s", $p["host"], $p["port"] ?? 3306, $p["dbname"]);
    $pdo = new PDO($dsn, $p["user"], $p["password"], [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $sql = "INSERT INTO users_anrs (user_id, anr_id, rwd, creator, created_at)
            SELECT u.id, :anr, 1, :creator, NOW()
            FROM users u
            WHERE NOT EXISTS (
                SELECT 1 FROM users_anrs ua WHERE ua.user_id = u.id AND ua.anr_id = :anr2
            )";
    $st = $pdo->prepare($sql);
    $st->execute([":anr" => $anr, ":anr2" => $anr, ":creator" => "create_qnrcs_analysis"]);
    echo $st->rowCount();
' "$LOCAL_CONFIG" "$anr_id")" || erro "nao foi possivel partilhar a analise com os utilizadores"
echo "  -> $n_partilhas utilizador(es) com leitura e escrita adicionado(s)."

echo "Concluido. Nova analise modelo com id: $anr_id"
