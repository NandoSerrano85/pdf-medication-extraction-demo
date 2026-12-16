// Tall man (mixed case) lettering for look-alike drug names, so that
// hydrALAZINE and hydrOXYzine are harder to mistake for each other.
//
// Sources, copied without changes:
// - FDA Name Differentiation Project list (page current as of 06/12/2026).
// - "FDA and ISMP Lists of Look-Alike Drug Names with Recommended Tall Man
//   (Mixed Case) Letters", ISMP 2023. The ISMP additions are widely used but
//   are not an official FDA list.
// Do not add or change a name from memory. Take it from one of those lists.

const FDA = [
  "acetaZOLAMIDE", "acetoHEXAMIDE", "buPROPion", "busPIRone", "CARBOplatin", "chlorproMAZINE",
  "chlorproPAMIDE", "CISplatin", "clomiPHENE", "clomiPRAMINE", "cycloSERINE", "cycloSPORINE",
  "DAUNOrubicin", "dimenhyDRINATE", "diphenhydrAMINE", "DOBUTamine", "DOPamine", "DOXOrubicin",
  "glipiZIDE", "glyBURIDE", "hydrALAZINE", "HYDROmorphone", "hydrOXYzine", "medroxyPROGESTERone",
  "methylPREDNISolone", "methylTESTOSTERone", "migALAstat", "migLUstat", "mitoXANTRONE",
  "niCARdipine", "NIFEdipine", "prednisoLONE", "predniSONE", "risperiDONE", "rOPINIRole",
  "sulfADIAZINE", "sulfiSOXAZOLE", "TOLAZamide", "TOLBUTamide", "traMADol", "traZODone",
  "vinBLAStine", "vinCRIStine",
];

const ISMP_GENERIC = [
  "ALfentanil", "ALPRAZolam", "aMILoride", "amLODIPine", "ARIPiprazole", "azaCITIDine",
  "azaTHIOprine", "BUPivacaine", "carBAMazepine", "ceFAZolin", "cefoTEtan", "cefOXitin",
  "cefTAZidime", "cefTRIAXone", "chlordiazePOXIDE", "cloBAZam", "clonazePAM", "cloNIDine",
  "cloZAPine", "cycloPHOSphamide", "DACTINomycin", "DAPTOmycin", "dexAMETHasone",
  "dexmedeTOMIDine", "diazePAM", "dilTIAZem", "DOCEtaxel", "droNABinol", "droPERidol",
  "DULoxetine", "ePHEDrine", "EPINEPHrine", "epiRUBicin", "eriBULin", "fentaNYL", "flavoxATE",
  "FLUoxetine", "fluPHENAZine", "fluvoxaMINE", "guaiFENesin", "guanFACINE",
  "hydroCHLOROthiazide", "HYDROcodone", "HYDROXYprogesterone", "IDArubicin", "idaruCIZUmab",
  "inFLIXimab", "ISOtretinoin", "lamiVUDine", "lamoTRIgine", "levETIRAcetam", "levOCARNitine",
  "levoFLOXacin", "LEVOleucovorin", "LORazepam", "metFORMIN", "methazolAMIDE", "methIMAzole",
  "metOLazone", "metroNIDAZOLE", "metyraPONE", "metyroSINE", "miFEPRIStone", "miSOPROStol",
  "mitoMYcin", "niMODipine", "OLANZapine", "OXcarbazepine", "oxyBUTYnin", "oxyCODONE",
  "oxyMORphone", "PACLitaxel", "PARoxetine", "PAZOPanib", "PEMEtrexed", "penicillAMINE",
  "PENTobarbital", "PHENobarbital", "PHYSostigmine", "PONATinib", "PRALAtrexate",
  "pyRIDostigmine", "QUEtiapine", "quiNIDine", "quiNINE", "RABEprazole", "raNITIdine",
  "rifAMPin", "rifAXIMin", "riMANTAdine", "riTUXimab", "romiDEPsin", "romiPLOStim",
  "ROPivacaine", "sAXagliptin", "SITagliptin", "SORAfenib", "SUFentanil", "sulfaSALAzine",
  "SUMAtriptan", "SUNItinib", "tiaGABine", "tiZANidine", "valACYclovir", "valGANciclovir",
  "ZOLMitriptan",
];

// Brand names start with a capital letter, as ISMP prints them.
const ISMP_BRAND = [
  "CeleBREX", "CeleXA", "DEPO-Medrol", "HumaLOG", "HumuLIN", "KlonoPIN", "LaMICtal", "LamISIL",
  "NexAVAR", "NexIUM", "NovoLIN", "NovoLOG", "OxyCONTIN", "PriLOSEC", "PROzac", "RisperDAL",
  "SandIMMUNE", "SandoSTATIN", "Solu-CORTEF", "SOLU-Medrol", "ZyPREXA", "ZyrTEC",
];

export const TALL_MAN: ReadonlyMap<string, string> = new Map(
  [...FDA, ...ISMP_GENERIC, ...ISMP_BRAND].map((name) => [name.toLowerCase(), name]),
);

// Rewrites every listed name in a piece of text. Other words are left alone.
//
// Only a whole word is ever matched. A word is a run of letters, in any
// alphabet, so a listed name inside a longer word is not touched, while a
// name with a salt or a strength after it ("hydroxyzine pamoate 25 mg") or a
// strength typed against it ("prednisone5mg") still is. No name on the lists
// has a space in it. The longest names are hyphenated brands such as
// SOLU-Medrol, and a hyphenated word is tried whole before its parts.
export function tallMan(text: string): string {
  return text.replace(/\p{L}+(?:-\p{L}+)*/gu, (word) => {
    const whole = TALL_MAN.get(word.toLowerCase());
    if (whole) return whole;
    if (!word.includes("-")) return word;
    return word
      .split("-")
      .map((part) => TALL_MAN.get(part.toLowerCase()) || part)
      .join("-");
  });
}
