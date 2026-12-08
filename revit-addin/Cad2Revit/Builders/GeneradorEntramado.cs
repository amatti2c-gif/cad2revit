using System;
using System.Collections.Generic;
using System.Linq;

namespace Cad2Revit
{
    /// <summary>Parámetros del entramado (los mismos del lego de tabique de madera de la app).</summary>
    public class ConfEntramado
    {
        public double B = 0.05;                 // cara vista de la pieza (a lo largo del muro), m
        public double H = 0.075;                // espesor de la pieza (en el espesor del muro), m; 0 = el del núcleo del muro
        public double SeparacionPies = 0.40;
        public double SeparacionHorizontales = 0.40;
        public bool Soleras = true;
        public bool RefuerzoVanos = true;
        public string Material = "Pino radiata";
        public FamiliaTipoDef FamiliaVertical = new() { Familia = "Dimension Lumber-Column", Tipo = "2x3" };
        public FamiliaTipoDef FamiliaHorizontal = new() { Familia = "Dimension Lumber", Tipo = "2x3" };
    }

    /// <summary>Vano de un muro en sus coordenadas: t a lo largo del eje (m desde el inicio), z absolutas (m).</summary>
    public struct VanoMuro
    {
        public double T0, T1, ZInf, ZSup;
        public bool Puerta;
    }

    /// <summary>
    /// Generador del entramado de madera, igual al de la app (parser/cad2revit/entramado.py): pies derechos,
    /// soleras, cadenetas, jambas, dinteles y alféizares. Todo en metros; el muro va de A a B en planta.
    /// </summary>
    public static class GeneradorEntramado
    {
        private const double Tol = 1e-6;

        private struct Vertical { public double T, Z0, Z1; public string Rol; }

        /// <param name="tope">altura superior del entramado en cada t (bajo una viga o un techo inclinado); null = zTope</param>
        /// <param name="quiebres">t donde cambia la pendiente de <paramref name="tope"/> (para la solera superior)</param>
        /// <param name="dobleInicio">esquina en el inicio, con este muro de largo hasta la cara exterior del otro: doble pie
        /// derecho (el otro muro llega con su pie derecho de borde contra ellos)</param>
        /// <param name="dobleFin">lo mismo en el final</param>
        public static List<PiezaDef> Generar(double[] a, double[] b, double zBase, double zTope, double recorte0,
                                             double recorte1, List<VanoMuro> aberturas, ConfEntramado c,
                                             Func<double, double> tope = null, IEnumerable<double> quiebres = null,
                                             IEnumerable<double> encuentros = null, bool dobleInicio = false, bool dobleFin = false)
        {
            var piezas = new List<PiezaDef>();
            double largo = Math.Sqrt(Math.Pow(b[0] - a[0], 2) + Math.Pow(b[1] - a[1], 2));
            if (largo < 1e-6) return piezas;
            double ux = (b[0] - a[0]) / largo, uy = (b[1] - a[1]) / largo;
            double bb = c.B, hh = c.H;
            double s0 = recorte0, s1 = largo - recorte1;
            if (s1 - s0 < 2 * bb) return piezas;
            double sol = c.Soleras ? bb : 0;
            double Tope(double t) => tope == null ? zTope : tope(Math.Min(Math.Max(t, s0), s1));
            var qs = new List<double> { s0, s1 };
            if (quiebres != null) qs.AddRange(quiebres.Where(t => t > s0 + 1e-6 && t < s1 - 1e-6));
            qs = qs.Distinct().OrderBy(t => t).ToList();
            double ZtEn(double t) => Tope(t) - sol;                  // cara inferior de la solera superior

            double[] P(double t, double z) => new[] { a[0] + ux * t, a[1] + uy * t, z };
            void Horizontal(double t0, double t1, double z, string rol)
            {
                if (t1 - t0 > 0.02) piezas.Add(new PiezaDef { Rol = rol, Inicio = P(t0, z), Fin = P(t1, z), Ancho = bb, Profundidad = hh });
            }

            // vanos recortados al tramo útil
            var vanos = new List<VanoMuro>();
            foreach (var v in aberturas)
            {
                double t0 = Math.Max(s0 + bb, v.T0), t1 = Math.Min(s1 - bb, v.T1);
                if (t1 - t0 < 0.05) continue;
                double zs = Math.Min(Math.Min(Tope(t0), Tope(t1)) - sol - bb, v.ZSup);
                vanos.Add(new VanoMuro { T0 = t0, T1 = t1, ZInf = v.ZInf, ZSup = zs, Puerta = v.Puerta || v.ZInf - zBase < 0.01 });
            }

            double zb = zBase + sol, zt = qs.Max(ZtEn);

            if (c.Soleras)
            {
                double t = s0;
                foreach (var v in vanos.Where(v => v.Puerta).OrderBy(v => v.T0))
                {
                    Horizontal(t, v.T0, zBase + bb / 2, "solera_inferior");
                    t = v.T1;
                }
                Horizontal(t, s1, zBase + bb / 2, "solera_inferior");
                // solera superior: un tramo por cada pendiente (horizontal bajo una viga o losa; inclinada bajo un techo)
                for (int i = 0; i + 1 < qs.Count; i++)
                    if (qs[i + 1] - qs[i] > 0.02)
                        piezas.Add(new PiezaDef { Rol = "solera_superior", Inicio = P(qs[i], Tope(qs[i]) - bb / 2),
                                                  Fin = P(qs[i + 1], Tope(qs[i + 1]) - bb / 2), Ancho = bb, Profundidad = hh });
            }

            var verticales = new List<Vertical>
            {
                // pies derechos de borde: contra el pilar o el extremo del muro (nunca se quitan)
                new() { T = s0 + bb / 2, Z0 = zb, Z1 = ZtEn(s0 + bb / 2), Rol = "pie_borde" },
                new() { T = s1 - bb / 2, Z0 = zb, Z1 = ZtEn(s1 - bb / 2), Rol = "pie_borde" },
            };
            // intermedios cada «SeparacionPies» desde el inicio y el último espacio con lo que quede; si ese espacio
            // queda muy chico (menos de 15 cm entre centros), no se pone el intermedio: queda solo el de borde
            const double MinUltimo = 0.15;
            const double MinCercano = 0.20;
            for (double t = s0 + c.SeparacionPies; t < s1 - bb / 2 - MinUltimo + Tol; t += c.SeparacionPies)
                verticales.Add(new Vertical { T = t, Z0 = zb, Z1 = ZtEn(t), Rol = "pie_derecho" });

            // esquina: doble pie derecho (el de borde más otro pegado a él); quita un intermedio que quede encima
            void Doble(double t)
            {
                verticales.RemoveAll(x => x.Rol == "pie_derecho" && Math.Abs(x.T - t) < bb + 0.03);
                verticales.Add(new Vertical { T = t, Z0 = zb, Z1 = ZtEn(t), Rol = "pie_esquina" });
            }
            if (dobleInicio && s1 - s0 > 4 * bb) Doble(s0 + 1.5 * bb);
            if (dobleFin && s1 - s0 > 4 * bb) Doble(s1 - 1.5 * bb);

            // encuentros con otros muros (en T o en esquina, sin pilar): un pie derecho en el eje del muro que llega, para
            // que su pie derecho de borde tenga dónde fijarse; reemplaza a los intermedios que quedan encima
            if (encuentros != null)
                foreach (var te in encuentros)
                {
                    if (te < s0 + bb || te > s1 - bb) continue;                  // junto al extremo: ya está el de borde
                    verticales.RemoveAll(x => x.Rol == "pie_derecho" && Math.Abs(x.T - te) < bb + 0.03);
                    if (verticales.Any(x => Math.Abs(x.T - te) < bb - Tol)) continue;
                    verticales.Add(new Vertical { T = te, Z0 = zb, Z1 = ZtEn(te), Rol = "pie_encuentro" });
                }

            if (c.RefuerzoVanos)
            {
                foreach (var v in vanos)
                {
                    var jambas = new[] { v.T0 - bb / 2, v.T1 + bb / 2 };
                    var nuevos = new List<Vertical>();
                    foreach (var x in verticales)
                    {
                        if (jambas.Any(j => Math.Abs(x.T - j) < bb - Tol)) continue;      // la reemplaza la jamba
                        if (v.T0 - Tol < x.T && x.T < v.T1 + Tol)
                        {
                            if (!v.Puerta) nuevos.Add(new Vertical { T = x.T, Z0 = zb, Z1 = v.ZInf - bb, Rol = "pie_derecho_corto" });
                            nuevos.Add(new Vertical { T = x.T, Z0 = v.ZSup + bb, Z1 = ZtEn(x.T), Rol = "pie_derecho_corto" });
                            continue;
                        }
                        nuevos.Add(x);
                    }
                    nuevos.AddRange(jambas.Select(j => new Vertical { T = j, Z0 = zb, Z1 = ZtEn(j), Rol = "jamba" }));
                    verticales = nuevos;
                    Horizontal(v.T0, v.T1, v.ZSup + bb / 2, "dintel");
                    if (!v.Puerta) Horizontal(v.T0, v.T1, v.ZInf - bb / 2, "alfeizar");
                }
            }

            // pie derecho de la modulación muy pegado a uno obligado (jamba, encuentro, esquina o borde): sobra; se quita
            // si quedan a menos de 20 cm entre ejes (evita grupos de 3-4 pies derechos juntos junto a vanos y encuentros)
            {
                var fijos = new HashSet<string> { "pie_borde", "pie_encuentro", "pie_esquina", "jamba" };
                var obligados = verticales.Where(x => fijos.Contains(x.Rol)).Select(x => x.T).ToList();
                verticales.RemoveAll(x => x.Rol == "pie_derecho" && obligados.Any(t => Math.Abs(t - x.T) < MinCercano - Tol));
            }

            // ninguna pieza dentro de un vano: con vanos que se cruzan (una puerta y un elemento que atraviesa el muro),
            // las jambas, dinteles o alféizares de uno no pueden pasar por el hueco del otro; se cortan en él
            if (vanos.Count > 0)
            {
                var vs = new List<Vertical>();
                foreach (var x in verticales)
                {
                    var partes = new List<(double z0, double z1)> { (x.Z0, x.Z1) };
                    foreach (var v in vanos)
                    {
                        if (!(v.T0 + 0.005 < x.T && x.T < v.T1 - 0.005)) continue;
                        double h0 = v.Puerta ? double.NegativeInfinity : v.ZInf - bb, h1 = v.ZSup + bb;
                        var nuevas = new List<(double, double)>();
                        foreach (var (z0, z1) in partes)
                        {
                            if (z1 <= h0 + Tol || z0 >= h1 - Tol) { nuevas.Add((z0, z1)); continue; }
                            if (z0 < h0) nuevas.Add((z0, h0));
                            if (z1 > h1) nuevas.Add((h1, z1));
                        }
                        partes = nuevas;
                    }
                    bool igual = partes.Count == 1 && Math.Abs(partes[0].z0 - x.Z0) < Tol && Math.Abs(partes[0].z1 - x.Z1) < Tol;
                    foreach (var (z0, z1) in partes)
                        vs.Add(new Vertical { T = x.T, Z0 = z0, Z1 = z1, Rol = igual ? x.Rol : "pie_derecho_corto" });
                }
                verticales = vs;
                var hs = new List<PiezaDef>();
                foreach (var pz in piezas)
                {
                    double z = pz.Inicio[2];
                    if (Math.Abs(pz.Fin[2] - z) > 1e-4) { hs.Add(pz); continue; }
                    double T(double[] q) => (q[0] - a[0]) * ux + (q[1] - a[1]) * uy;
                    var tramosH = new List<(double t0, double t1)> { (Math.Min(T(pz.Inicio), T(pz.Fin)), Math.Max(T(pz.Inicio), T(pz.Fin))) };
                    foreach (var v in vanos)
                    {
                        if (!(z > v.ZInf + 0.005 && z < v.ZSup - 0.005)) continue;    // a la altura del hueco
                        var nuevos = new List<(double, double)>();
                        foreach (var (t0, t1) in tramosH)
                        {
                            if (t1 <= v.T0 + Tol || t0 >= v.T1 - Tol) { nuevos.Add((t0, t1)); continue; }
                            if (t0 < v.T0) nuevos.Add((t0, v.T0));
                            if (t1 > v.T1) nuevos.Add((v.T1, t1));
                        }
                        tramosH = nuevos;
                    }
                    if (tramosH.Count == 1 && Math.Abs(tramosH[0].t1 - tramosH[0].t0 - Math.Abs(T(pz.Fin) - T(pz.Inicio))) < Tol) { hs.Add(pz); continue; }
                    foreach (var (t0, t1) in tramosH)
                        if (t1 - t0 > 0.02)
                            hs.Add(new PiezaDef { Rol = pz.Rol, Inicio = P(t0, z), Fin = P(t1, z), Ancho = pz.Ancho, Profundidad = pz.Profundidad });
                }
                piezas.Clear();
                piezas.AddRange(hs);
            }

            verticales = verticales.Where(x => x.Z1 - x.Z0 > 0.02).OrderBy(x => x.T).ToList();
            foreach (var x in verticales)
                piezas.Add(new PiezaDef { Rol = x.Rol, Inicio = P(x.T, x.Z0), Fin = P(x.T, x.Z1), Ancho = bb, Profundidad = hh });

            // cadenetas entre pies derechos
            for (double zc = zBase + c.SeparacionHorizontales; zc + bb / 2 < zt - Tol; zc += c.SeparacionHorizontales)
            {
                if (zc - bb / 2 < zb - Tol) continue;
                var cruzan = verticales.Where(x => x.Z0 < zc - bb / 2 + Tol && x.Z1 > zc + bb / 2 - Tol).OrderBy(x => x.T).ToList();
                for (int i = 0; i + 1 < cruzan.Count; i++)
                {
                    double g0 = cruzan[i].T + bb / 2, g1 = cruzan[i + 1].T - bb / 2;
                    if (g1 - g0 < 0.02) continue;
                    double gm = (g0 + g1) / 2;
                    if (vanos.Any(v => v.T0 - bb <= gm && gm <= v.T1 + bb && v.ZInf - 2 * bb <= zc && zc <= v.ZSup + 2 * bb)) continue;
                    Horizontal(g0, g1, zc, "cadeneta");
                }
            }
            return piezas;
        }
    }

}
