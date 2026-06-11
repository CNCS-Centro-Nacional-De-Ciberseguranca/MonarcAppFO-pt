# -*- coding: utf-8 -*-
"""Generate the self-contained ("pure") phinx migration for the QNRCS Anexo III
recommendation sets, embedding the data inline (no external JSON file).

Inputs (all files, so the generated migration stays self-contained):
  * scripts/qnrcs_anexo3.json      — 151 extracted rows (level, control_code, …)
  * scripts/qnrcs_simplified.json  — same rows with the measure rewritten to drop
                                     obligation verbs ("deve" → infinitive / "É
                                     recomendado que …"); used for the description.
  * scripts/qnrcs_objectives.json  — code → control objective (QNRCS referential
                                     measures.label1, pt-PT); used as the comment.

One recommendation set, one recommendation per control code. The description
groups the control's conformity levels (Nível Básico / Substancial / Elevado,
simplified text); the comment is the summarized recommendation (objective, no
levels); importance = highest level reached. Deterministic uuid5 → idempotent.
"""
import json
import uuid

SRC = "scripts/qnrcs_anexo3.json"
SIMP_SRC = "scripts/qnrcs_simplified.json"
OBJ_SRC = "scripts/qnrcs_objectives.json"
OUT = "../zm-client/migrations/db/20260611120000_add_qnrcs_anexo_iii_recommendations.php"

NS = uuid.UUID("9f1d2c3b-4a5e-6f70-8192-a3b4c5d6e7f0")
LEVELS = ["Básico", "Substancial", "Elevado"]
IMPORTANCE = {"Básico": 1, "Substancial": 2, "Elevado": 3}
ANR_UUID = str(uuid.uuid5(NS, "anr:QNRCS-modelo"))
ANR_LABEL = "QNRCS – Análise Modelo (Medidas Mínimas)"


def php(s):
    """Encode a Python string as a single-quoted PHP string literal."""
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def php_dq(s):
    """Encode as a double-quoted PHP string, keeping \\r\\n as escape sequences so
    the embedded line breaks survive git line-ending normalisation (the file has
    no literal CR/LF inside the literal; PHP produces them at runtime)."""
    s = str(s).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    s = s.replace("\r", "\\r").replace("\n", "\\n")
    return '"' + s + '"'


def build_sets(rows, simplified, objectives):
    """A single recommendation set, ONE recommendation per control code.

    A control may be required at several conformity levels; all of them are
    combined into that recommendation's description, each level a block
    "Nível <level>" + a single line break + the (simplified, obligation-verb-free)
    measure, with a blank line between levels:

        Nível Básico
        <medida simplificada>

        Nível Substancial
        <medida simplificada>

    The comment is the summarized recommendation — the control objective, with no
    levels. importance = the highest level the control reaches. Positions follow
    each control's first appearance (Básico → Substancial → Elevado).
    """
    by_code, order = {}, 0
    for lvl in LEVELS:
        for r in rows:
            if r["level"] != lvl:
                continue
            code = r["control_code"]
            if code not in by_code:
                by_code[code] = {"order": order, "levels": []}
                order += 1
            by_code[code]["levels"].append((lvl, simplified[(lvl, code)]))

    recs = []
    for code, info in sorted(by_code.items(), key=lambda kv: kv[1]["order"]):
        recs.append({
            "uuid": str(uuid.uuid5(NS, f"rec:{code}")),
            "code": code,
            "description": "\r\n\r\n".join(f"Nível {lvl}\r\n{med}" for lvl, med in info["levels"]),
            "comment": objectives[code],
            "importance": max(IMPORTANCE[lvl] for lvl, _ in info["levels"]),
            "position": info["order"] + 1,
        })
    return [{
        "uuid": str(uuid.uuid5(NS, "set:QNRCS")),
        "label": "QNRCS – Medidas Mínimas de Cibersegurança",
        "recommendations": recs,
    }]


def render_data_method(sets):
    lines = ["    private function data(): array", "    {", "        return ["]
    lines.append(f"            'anr' => ['uuid' => {php(ANR_UUID)}, 'label' => {php(ANR_LABEL)}],")
    lines.append("            'sets' => [")
    for s in sets:
        lines.append("                [")
        lines.append(f"                    'uuid' => {php(s['uuid'])},")
        lines.append(f"                    'label' => {php(s['label'])},")
        lines.append("                    'recommendations' => [")
        for r in s["recommendations"]:
            lines.append(
                "                        ["
                f"'uuid' => {php(r['uuid'])}, 'code' => {php(r['code'])}, "
                f"'importance' => {r['importance']}, 'position' => {r['position']}, "
                f"'description' => {php_dq(r['description'])}, 'comment' => {php(r['comment'])}],"
            )
        lines.append("                    ],")
        lines.append("                ],")
    lines.append("            ],")
    lines.append("        ];")
    lines.append("    }")
    return "\n".join(lines)


HEADER = '''<?php
declare(strict_types=1);

use Phinx\\Migration\\AbstractMigration;

/**
 * Seeds the QNRCS Anexo III "Medidas de Cibersegurança Mínimas" as a single
 * MONARC recommendation set inside a dedicated model analysis (ANR) in
 * monarc_cli.
 *
 * Recommendations only exist per-ANR in MONARC, so a model ANR is created to
 * host them; users duplicate that analysis to reuse the recommendation library.
 * One recommendation set ("QNRCS – Medidas Mínimas de Cibersegurança") with one
 * recommendation per control code. A control required at several conformity
 * levels combines them in the same description, each level a block:
 *     Nível Básico
 *     <medida>
 *
 *     Nível Substancial
 *     <medida>
 * (one line break after the header, a blank line between levels). The measures
 * are written without obligation verbs ("deve" → infinitive, or "É recomendado
 * que …"). The comment is the summarized recommendation (the control objective,
 * no levels); importance = the highest level reached; code = the control code.
 *
 * The model ANR is cloned from an existing Portuguese reference analysis (ANR 19
 * "Análise Risco Importação MOSP" by default) so it carries valid scales and is
 * openable/duplicable. Everything keys on fixed UUIDs, so the migration is
 * idempotent and fully reversible.
 *
 * Data is embedded inline (generated by scripts/build_qnrcs_reco_data.py from
 * scripts/qnrcs_anexo3.json) — no external data file is required.
 */
final class AddQnrcsAnexoIiiRecommendations extends AbstractMigration
{
    private const REFERENCE_ANR_ID = 19;
    private const CREATOR = 'QNRCS Anexo III migration';

    /** All anr-scoped scaffolding cloned for the model ANR / removed on rollback. */
    private const SCALE_TABLES = [
        'operational_risks_scales_comments',
        'operational_risks_scales_types',
        'operational_risks_scales',
        'scales_comments',
        'scales_impact_types',
        'scales',
        'soa_scale_comments',
    ];

    public function up(): void
    {
        $pdo = $this->getAdapter()->getConnection();
        $data = $this->data();

        $anrId = $this->ensureModelAnr($pdo, $data['anr']['uuid'], $data['anr']['label']);

        foreach ($data['sets'] as $set) {
            $this->execute(
                'INSERT INTO recommandations_sets (uuid, anr_id, label, label1, label2, creator, created_at)
                 VALUES (:uuid, :anr_id, :label, :label, :label, :creator, NOW())
                 ON DUPLICATE KEY UPDATE label = VALUES(label), label1 = VALUES(label1)',
                ['uuid' => $set['uuid'], 'anr_id' => $anrId, 'label' => $set['label'], 'creator' => self::CREATOR]
            );

            foreach ($set['recommendations'] as $rec) {
                $this->execute(
                    'INSERT INTO recommandations
                        (uuid, anr_id, recommandation_set_uuid, code, description,
                         importance, position, comment, status, creator, created_at)
                     VALUES
                        (:uuid, :anr_id, :set_uuid, :code, :description,
                         :importance, :position, :comment, 1, :creator, NOW())
                     ON DUPLICATE KEY UPDATE
                         recommandation_set_uuid = VALUES(recommandation_set_uuid),
                         code = VALUES(code),
                         description = VALUES(description),
                         importance = VALUES(importance),
                         position = VALUES(position),
                         comment = VALUES(comment)',
                    [
                        'uuid' => $rec['uuid'],
                        'anr_id' => $anrId,
                        'set_uuid' => $set['uuid'],
                        'code' => $rec['code'],
                        'description' => $rec['description'],
                        'importance' => $rec['importance'],
                        'position' => $rec['position'],
                        'comment' => $rec['comment'],
                        'creator' => self::CREATOR,
                    ]
                );
            }
        }
    }

    public function down(): void
    {
        $pdo = $this->getAdapter()->getConnection();
        $data = $this->data();

        $row = $this->fetchRow(sprintf('SELECT id FROM anrs WHERE uuid = %s', $pdo->quote($data['anr']['uuid'])));
        if (!$row) {
            return;
        }
        $anrId = (int) $row['id'];

        // recommandations are removed by the FK cascade when the sets are deleted.
        foreach ($data['sets'] as $set) {
            $this->execute(
                'DELETE FROM recommandations_sets WHERE uuid = :uuid AND anr_id = :anr_id',
                ['uuid' => $set['uuid'], 'anr_id' => $anrId]
            );
        }

        foreach (self::SCALE_TABLES as $table) {
            $this->execute("DELETE FROM {$table} WHERE anr_id = " . $anrId);
        }
        $this->execute('DELETE FROM anrs WHERE id = ' . $anrId);
    }

    /**
     * Return the model ANR id, creating it (cloned from the reference Portuguese
     * analysis) when absent.
     */
    private function ensureModelAnr(\\PDO $pdo, string $anrUuid, string $label): int
    {
        $row = $this->fetchRow(sprintf('SELECT id FROM anrs WHERE uuid = %s', $pdo->quote($anrUuid)));
        if ($row) {
            return (int) $row['id'];
        }

        $sourceId = $this->resolveSourceAnrId();
        if ($sourceId !== null) {
            $anrId = $this->cloneAnrRow($pdo, $sourceId, $anrUuid, $label);
            $this->cloneScales($pdo, $sourceId, $anrId);
        } else {
            // Fallback (e.g. fresh install with no analyses yet): a minimal
            // Portuguese ANR without scales still hosts the recommendation sets.
            $this->execute(
                "INSERT INTO anrs (uuid, label, language, language_code, status, creator, created_at)
                 VALUES (:uuid, :label, 1, 'pt', 1, :creator, NOW())",
                ['uuid' => $anrUuid, 'label' => $label, 'creator' => self::CREATOR]
            );
            $anrId = (int) $pdo->lastInsertId();
        }

        return $anrId;
    }

    /** Prefer the configured reference analysis; otherwise the first ANR that has scales. */
    private function resolveSourceAnrId(): ?int
    {
        $row = $this->fetchRow(
            'SELECT a.id FROM anrs a
             JOIN scales s ON s.anr_id = a.id
             WHERE a.id = ' . self::REFERENCE_ANR_ID . '
             GROUP BY a.id LIMIT 1'
        );
        if ($row) {
            return (int) $row['id'];
        }
        $row = $this->fetchRow(
            'SELECT anr_id FROM scales GROUP BY anr_id HAVING COUNT(*) >= 3 ORDER BY anr_id LIMIT 1'
        );

        return $row ? (int) $row['anr_id'] : null;
    }

    /** Copy the source anrs row (all columns but id), overriding uuid/label/model. */
    private function cloneAnrRow(\\PDO $pdo, int $sourceId, string $anrUuid, string $label): int
    {
        $columns = array_map(
            static fn(array $c) => $c['Field'],
            $this->fetchAll('SHOW COLUMNS FROM anrs')
        );
        $columns = array_values(array_filter($columns, static fn($c) => $c !== 'id'));

        $source = $this->fetchRow(sprintf('SELECT * FROM anrs WHERE id = %d', $sourceId));
        $source['uuid'] = $anrUuid;
        $source['label'] = $label;
        foreach (['label1', 'label2', 'label3', 'label4'] as $l) {
            if (array_key_exists($l, $source)) {
                $source[$l] = $label;
            }
        }
        $source['model_id'] = null;          // a standalone model, not tied to a BO model
        $source['created_at'] = date('Y-m-d H:i:s');
        $source['updated_at'] = null;

        $placeholders = implode(', ', array_map(static fn($c) => ':' . $c, $columns));
        $params = [];
        foreach ($columns as $c) {
            $params[$c] = $source[$c] ?? null;
        }
        $this->execute(
            'INSERT INTO anrs (' . implode(', ', $columns) . ") VALUES ($placeholders)",
            $params
        );

        return (int) $pdo->lastInsertId();
    }

    /** Clone every anr-scoped scale row from $sourceId to $anrId, remapping PK ids. */
    private function cloneScales(\\PDO $pdo, int $sourceId, int $anrId): void
    {
        $scaleMap = $this->copyRows($pdo, 'scales', $sourceId, $anrId, [], ['type', 'min', 'max']);
        $impactMap = $this->copyRows($pdo, 'scales_impact_types', $sourceId, $anrId,
            ['scale_id' => $scaleMap],
            ['scale_id', 'type', 'label1', 'label2', 'label3', 'label4', 'is_sys', 'is_hidden']);
        $this->copyRows($pdo, 'scales_comments', $sourceId, $anrId,
            ['scale_id' => $scaleMap, 'scale_type_impact_id' => $impactMap],
            ['scale_id', 'scale_type_impact_id', 'scale_value', 'scale_index',
             'comment1', 'comment2', 'comment3', 'comment4']);

        $opScaleMap = $this->copyRows($pdo, 'operational_risks_scales', $sourceId, $anrId, [],
            ['type', 'min', 'max']);
        $opTypeMap = $this->copyRows($pdo, 'operational_risks_scales_types', $sourceId, $anrId,
            ['operational_risk_scale_id' => $opScaleMap],
            ['operational_risk_scale_id', 'label_translation_key', 'is_hidden', 'label']);
        $this->copyRows($pdo, 'operational_risks_scales_comments', $sourceId, $anrId,
            ['operational_risk_scale_id' => $opScaleMap, 'operational_risk_scale_type_id' => $opTypeMap],
            ['operational_risk_scale_id', 'operational_risk_scale_type_id', 'scale_value',
             'scale_index', 'comment_translation_key', 'is_hidden', 'comment']);

        $this->copyRows($pdo, 'soa_scale_comments', $sourceId, $anrId, [],
            ['scale_index', 'colour', 'comment_translation_key', 'is_hidden', 'comment']);
    }

    /**
     * Copy rows of $table for the source ANR into $anrId, remapping foreign-key
     * columns through the given old->new id maps. Returns the old->new id map of
     * the inserted rows (their primary key), for chaining to child tables.
     *
     * @param array<string,array<int,int>> $fkMaps  column => (oldParentId => newParentId)
     * @param string[] $cols  data columns to copy (besides anr_id and the remapped FKs)
     * @return array<int,int>
     */
    private function copyRows(\\PDO $pdo, string $table, int $sourceId, int $anrId, array $fkMaps, array $cols): array
    {
        $idMap = [];
        $rows = $this->fetchAll(sprintf('SELECT * FROM %s WHERE anr_id = %d ORDER BY id', $table, $sourceId));
        foreach ($rows as $row) {
            $insertCols = ['anr_id'];
            $params = ['anr_id' => $anrId];
            foreach ($cols as $c) {
                $value = $row[$c] ?? null;
                if (isset($fkMaps[$c]) && $value !== null) {
                    $value = $fkMaps[$c][(int) $value] ?? null;
                }
                $insertCols[] = $c;
                $params[$c] = $value;
            }
            $insertCols[] = 'creator';
            $params['creator'] = self::CREATOR;
            $insertCols[] = 'created_at';
            $params['created_at'] = date('Y-m-d H:i:s');

            $placeholders = implode(', ', array_map(static fn($c) => ':' . $c, $insertCols));
            $this->execute(
                'INSERT INTO ' . $table . ' (' . implode(', ', $insertCols) . ") VALUES ($placeholders)",
                $params
            );
            $idMap[(int) $row['id']] = (int) $pdo->lastInsertId();
        }

        return $idMap;
    }

'''

FOOTER = "}\n"


def main():
    rows = json.load(open(SRC, encoding="utf-8"))
    simp_rows = json.load(open(SIMP_SRC, encoding="utf-8"))
    simplified = {(r["level"], r["control_code"]): r["medida"] for r in simp_rows}
    objectives = json.load(open(OBJ_SRC, encoding="utf-8"))
    sets = build_sets(rows, simplified, objectives)
    content = HEADER + render_data_method(sets) + "\n" + FOOTER
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(content)

    total = sum(len(s["recommendations"]) for s in sets)
    print("wrote", OUT)
    print("anr uuid:", ANR_UUID)
    for s in sets:
        print(f"  {s['label']}: {len(s['recommendations'])} recs")
    print("total recs:", total)


if __name__ == "__main__":
    main()
