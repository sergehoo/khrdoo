/** @odoo-module **/

import { Component, useState, onWillStart } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { download } from "@web/core/network/download";

/**
 * Squelette complet de la réponse serveur.
 *
 * Il est fusionné à chaque chargement (`Object.assign({}, EMPTY, data)`) et
 * section par section. Sans cela, un bloc tombé côté serveur renverrait une
 * clé absente, un `t-foreach` d'OWL lèverait « Invalid loop expression » et
 * c'est TOUT le tableau qui deviendrait blanc — pas seulement le bloc fautif.
 */
const EMPTY = {
    meta: {
        schema: 2, today: "", alert_days: 30, horizons: [30, 60, 90, 180],
        company_id: false, companies: [], scope: 0, errors: {},
        can_export: false, can_see_sensitive: false,
    },
    kpis: {},
    distribution: {
        by_department: [], by_gender: [], by_marital: [],
        by_category: [], by_company: [],
    },
    contracts: {
        available: false, alert_days: 30,
        kpis: { due: 0, overdue: 0, trial: 0, open: 0, fixed_term: 0, permanent: 0 },
        due_rows: [], due_more: 0, overdue_rows: [], overdue_more: 0,
        by_company: [], schedule: [], headcount_wall: [], by_state: [], duration: [],
    },
    movements: {
        available: false, source: "", flow: [], headcount: [], seniority: [],
        ages: [], departure_reasons: [],
        kpis: { hires_12m: 0, exits_12m: 0, turnover: null, departures_total: 0 },
    },
    leaves: {
        available: false, monthly: [], by_type: [], by_department: [], top: [],
        kpis: { pending: 0, oldest_pending_days: 0, absent_today: 0, absent_week: 0, days_year: 0 },
    },
    quality: { rows: [], clean: true },
    apps: { sections: [] },
};

/** Fusion défensive : chaque section garde sa forme même si le serveur l'omet. */
function fusionner(recu) {
    const data = Object.assign({}, EMPTY, recu || {});
    for (const cle of ["meta", "distribution", "contracts", "movements", "leaves", "quality", "apps"]) {
        data[cle] = Object.assign({}, EMPTY[cle], (recu && recu[cle]) || {});
        for (const sous of ["kpis"]) {
            if (EMPTY[cle][sous]) {
                data[cle][sous] = Object.assign({}, EMPTY[cle][sous], data[cle][sous] || {});
            }
        }
    }
    data.kpis = Object.assign({}, recu && recu.kpis);
    return data;
}

const ONGLETS = [
    { id: "alertes", label: "Alertes contrats", icone: "fa-exclamation-triangle" },
    { id: "effectifs", label: "Effectifs", icone: "fa-users" },
    { id: "mouvements", label: "Mouvements", icone: "fa-exchange" },
    { id: "conges", label: "Congés", icone: "fa-calendar" },
    { id: "groupe", label: "Groupe", icone: "fa-th-large" },
    { id: "qualite", label: "Qualité des données", icone: "fa-check-circle" },
];

const HORIZON_LABEL = { 30: "30 jours", 60: "60 jours", 90: "90 jours", 180: "6 mois" };

export class KaydanHrDashboard extends Component {
    static template = "kaydan_hr_dashboard.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.onglets = ONGLETS;
        this.state = useState({
            loading: true,
            erreur: "",
            companyId: false,
            alertDays: 30,
            onglet: "alertes",
            exporting: "",
            data: fusionner(null),
        });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.erreur = "";
        try {
            const data = await this.orm.call(
                "hr.employee", "get_kaydan_dashboard_data",
                [this.state.companyId || false, { alert_days: this.state.alertDays }]
            );
            this.state.data = fusionner(data);
            this.state.alertDays = this.state.data.meta.alert_days;
        } catch (e) {
            // Une erreur serveur ne doit pas laisser un écran vide sans
            // explication : on la montre et on garde la structure vide.
            this.state.data = fusionner(null);
            this.state.erreur = (e && e.data && e.data.message) || (e && e.message)
                || "Le tableau de bord n'a pas pu être chargé.";
        } finally {
            this.state.loading = false;
        }
    }

    async onCompanyChange(ev) {
        const v = ev.target.value;
        this.state.companyId = v ? parseInt(v, 10) : false;
        await this.load();
    }

    async onHorizonChange(ev) {
        this.state.alertDays = parseInt(ev.target.value, 10) || 30;
        await this.load();
    }

    setOnglet(id) {
        this.state.onglet = id;
    }

    horizonLabel(j) {
        return HORIZON_LABEL[j] || `${j} jours`;
    }

    // ------------------------------------------------------------------
    //  Navigation vers les enregistrements
    // ------------------------------------------------------------------
    get contextSociete() {
        const ids = this.state.companyId
            ? [this.state.companyId]
            : this.state.data.meta.companies.map((c) => c.id);
        return { allowed_company_ids: ids };
    }

    ouvrirEmploye(id) {
        if (!id) { return; }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.employee",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
            context: this.contextSociete,
        });
    }

    ouvrirListe(nom, model, domain) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: nom,
            res_model: model,
            domain: domain,
            views: [[false, "list"], [false, "form"]],
            target: "current",
            context: this.contextSociete,
        });
    }

    /** Ouvre la liste Odoo des contrats de l'alerte — le « + N autres ». */
    ouvrirEcheances(depasse) {
        const ids = this.state.companyId
            ? [this.state.companyId]
            : this.state.data.meta.companies.map((c) => c.id);
        const today = this.state.data.meta.today;
        const domaine = [
            ["company_id", "in", ids],
            ["state", "=", "open"],
            ["date_end", "!=", false],
        ];
        if (depasse) {
            domaine.push(["date_end", "<", today]);
        } else {
            domaine.push(["date_end", ">=", today]);
            domaine.push(["date_end", "<=", this.dateHorizon]);
        }
        this.ouvrirListe(
            depasse ? "Contrats échus encore ouverts" : "Contrats à échéance",
            "hr.contract", domaine);
    }

    get dateHorizon() {
        const d = new Date(this.state.data.meta.today);
        d.setDate(d.getDate() + this.state.alertDays);
        return d.toISOString().slice(0, 10);
    }

    // ------------------------------------------------------------------
    //  Export
    // ------------------------------------------------------------------
    async exporter(dataset, format) {
        if (this.state.exporting) { return; }
        this.state.exporting = dataset + format;
        try {
            await download({
                url: "/kaydan_hr_dashboard/export",
                data: {
                    dataset: dataset,
                    format: format,
                    company_id: this.state.companyId || "",
                    alert_days: this.state.alertDays,
                },
            });
        } catch (e) {
            this.notification.add(
                (e && e.message) || "L'export a échoué.",
                { type: "danger", title: "Export" });
        } finally {
            this.state.exporting = "";
        }
    }

    // ------------------------------------------------------------------
    //  Mise en forme
    // ------------------------------------------------------------------
    /** Cartes du bandeau supérieur, dans l'ordre d'importance métier. */
    get cartes() {
        const k = this.state.data.kpis || {};
        const defs = [
            ["overdue", "Contrats échus non clôturés", "danger"],
            ["due", `Échéances sous ${this.horizonLabel(this.state.alertDays)}`, "warning"],
            ["total", "Effectif total", ""],
            ["departments", "Départements", ""],
            ["companies", "Sociétés", ""],
            ["hires_12m", "Entrées (12 mois)", ""],
            ["exits_12m", "Sorties (12 mois)", ""],
            ["absent_today", "Absents aujourd'hui", ""],
            ["pending_leaves", "Congés à approuver", ""],
            ["present_now", "Présents maintenant", ""],
        ];
        return defs
            .filter(([cle]) => k[cle] !== undefined && k[cle] !== null)
            .map(([cle, label, niveau]) => ({
                cle, label, value: k[cle],
                niveau: k[cle] > 0 ? niveau : "",
            }));
    }

    /** L'utilisateur peut exporter, mais pas les jeux contenant des données
     *  personnelles : on le lui dit plutôt que de lui servir une erreur. */
    get avertirSensible() {
        const m = this.state.data.meta;
        return m.can_export && !m.can_see_sensitive;
    }

    /** Le module Congés répond, mais la base ne contient encore rien. */
    get congesVides() {
        const l = this.state.data.leaves;
        return l.available && !l.kpis.days_year && !l.kpis.pending;
    }

    get messagesErreur() {
        const e = this.state.data.meta.errors || {};
        return Object.keys(e).map((cle) => ({ bloc: cle, message: e[cle] }));
    }

    /** Taux de rotation : « — » tant qu'aucun départ n'a jamais été saisi. */
    get rotation() {
        const t = this.state.data.movements.kpis.turnover;
        return t === null || t === undefined ? null : t;
    }

    jours(n) {
        if (n < 0) { return `échu depuis ${-n} j`; }
        if (n === 0) { return "aujourd'hui"; }
        return `dans ${n} j`;
    }

    niveauLigne(n) {
        if (n < 0) { return "table-danger"; }
        if (n <= 7) { return "table-warning"; }
        return "";
    }
}

registry.category("actions").add("kaydan_hr_dashboard", KaydanHrDashboard);
