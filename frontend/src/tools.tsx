import { useState } from "react";
import { operations, type Tool } from "./api";

const formats = [["jpeg", "JPEG"], ["png", "PNG"], ["webp", "WebP"]] as const;
const fits = [["contain", "Fit inside"], ["pad", "Pad to fit"], ["crop", "Center crop"]] as const;
const legacy = ["resize", "compress", "grayscale", "jpeg_to_png", "png_to_jpeg"] as const;
type Legacy = typeof legacy[number];

const presets = [
  { label: "Instagram post", width: 1080, height: 1080, format: "jpeg", fit: "pad" },
  { label: "Instagram story", width: 1080, height: 1920, format: "jpeg", fit: "pad" },
  { label: "YouTube thumbnail", width: 1280, height: 720, format: "jpeg", fit: "pad" },
  { label: "Web preview", width: 1200, height: 630, format: "webp", fit: "pad" },
];
const custom = { label: "Custom output", width: 1200, height: 900, format: "webp", fit: "contain" };

export const advanced = ["smart_fit", "smart_compress", "creator_studio", "workflow"] as const;
export const toolDetails: Record<Tool, string> = {
  smart_fit: "Set dimensions and format, with an optional file size target.",
  smart_compress: "Choose an output quality or fit a file size budget.",
  creator_studio: "Create up to four outputs from one image.",
  workflow: "Run up to four operations in order on each image.",
  resize: "Resize within a width or height while keeping the aspect ratio.",
  compress: "Create a compressed JPEG at a chosen quality.",
  grayscale: "Convert color images to grayscale.",
  jpeg_to_png: "Convert JPEG images to PNG.",
  png_to_jpeg: "Convert PNG images to JPEG.",
};

function Options({ values }: { values: ReadonlyArray<readonly [string, string]> }) {
  return <>{values.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</>;
}

function Dimensions({ prefix = "", exact = false, width = 1200, height }: {
  prefix?: string; exact?: boolean; width?: number; height?: number;
}) {
  return <div className="fields two">
    <label>{exact ? "Width (px)" : "Max width (px)"}<input name={prefix + "width"} type="number" min="1" max="5000"
      defaultValue={width} required={exact} inputMode="numeric" /></label>
    <label>{exact ? "Height (px)" : "Max height (px)"}<input name={prefix + "height"} type="number" min="1" max="5000"
      defaultValue={height} required={exact} inputMode="numeric" placeholder={exact ? undefined : "Keep ratio"} /></label>
  </div>;
}

function Quality({ prefix = "", initial = 90, label = "Quality" }: { prefix?: string; initial?: number; label?: string }) {
  const [value, setValue] = useState(initial);
  return <label className="quality"><span>{label} <strong>{value}%</strong></span>
    <input aria-label={label} name={prefix + "quality"} type="range" min="10" max="95" value={value}
      onChange={(event) => setValue(Number(event.target.value))} />
  </label>;
}

function SmartSettings({ fit }: { fit: boolean }) {
  const [format, setFormat] = useState(fit ? "webp" : "jpeg");
  const [target, setTarget] = useState(false);
  return <div className="fields">
    {fit && <Dimensions exact height={900} />}
    <div className={"fields" + (fit ? " two" : "")}>
      <label>Output format<select aria-label="Output format" name="format" value={format} onChange={(event) => setFormat(event.target.value)}>
        <Options values={formats} />
      </select></label>
      {fit && <label>Fit method<select aria-label="Fit method" name="fit"><Options values={fits} /></select></label>}
    </div>
    <label>{fit ? "File size limit" : "Compression mode"}
      <select aria-label={fit ? "File size limit" : "Compression mode"} value={target ? "size" : "quality"}
        onChange={(event) => setTarget(event.target.value === "size")}>
        <option value="quality">{fit ? "No size target" : "Quality"}</option>
        <option value="size">Target size</option>
      </select>
    </label>
    {target && <label>Target size (KiB)<input name="target" type="number" min="0.001" max="12288" step="any"
      defaultValue="250" required inputMode="decimal" /></label>}
    {format === "png" ? <p className="hint">PNG uses lossless encoding. Some size targets may be too small.</p> : <>
      <Quality label={target ? "Maximum quality" : "Quality"} />
      {target && <label>Minimum quality (%)<input name="min_quality" type="number" min="10" max="95"
        defaultValue="50" required inputMode="numeric" /></label>}
    </>}
    {fit && <p className="hint">Fit inside keeps the aspect ratio. Pad adds a border. Crop fills the exact size without enlarging the original.</p>}
  </div>;
}

function CreatorSettings() {
  const [outputs, setOutputs] = useState([{ id: 1, ...presets[0] }]);
  const [preset, setPreset] = useState("1");
  const [next, setNext] = useState(2);
  return <div className="fields">
    {outputs.map(({ id, label, width, height, format, fit }, index) => <fieldset key={id} className="subpanel">
      <legend>Output {index + 1}</legend>
      <input type="hidden" name="output" value={id} />
      <label>Output name<input name={id + "-label"} defaultValue={label} required maxLength={60} /></label>
      <Dimensions prefix={id + "-"} exact width={width} height={height} />
      <div className="fields two">
        <label>Output format<select aria-label="Output format" name={id + "-format"} defaultValue={format}><Options values={formats} /></select></label>
        <label>Fit method<select aria-label="Fit method" name={id + "-fit"} defaultValue={fit}><Options values={fits} /></select></label>
      </div>
      <button type="button" className="text-button" disabled={outputs.length === 1} aria-label={"Remove output " + (index + 1)}
        onClick={() => setOutputs((items) => items.filter((item) => item.id !== id))}>Remove output</button>
    </fieldset>)}
    <div className="fields add-row">
      <label>Platform preset<select aria-label="Platform preset" value={preset} onChange={(event) => setPreset(event.target.value)}>
        {presets.map((item, index) => <option key={item.label} value={index}>{item.label}</option>)}
        <option value="custom">Custom dimensions</option>
      </select></label>
      <button className="button secondary" type="button" disabled={outputs.length === 4} onClick={() => {
        setOutputs((items) => [...items, { id: next, ...(preset === "custom" ? custom : presets[Number(preset)]) }]);
        setNext(next + 1);
      }}>Add output</button>
    </div>
    <p className="hint">Each output is processed as its own job. Up to 4 outputs per image.</p>
  </div>;
}

function WorkflowSettings() {
  const [steps, setSteps] = useState<Array<{ id: number; name: Legacy }>>([{ id: 1, name: "resize" }]);
  const [next, setNext] = useState(2);
  function move(index: number, direction: number) {
    setSteps((items) => {
      const ordered = [...items];
      [ordered[index], ordered[index + direction]] = [ordered[index + direction], ordered[index]];
      return ordered;
    });
  }

  return <div className="fields">
    {steps.map(({ id, name }, index) => <fieldset key={id} className="subpanel">
      <legend>Step {index + 1}</legend>
      <input type="hidden" name="step" value={id} />
      <label>Operation<select aria-label="Operation" name={id + "-name"} value={name} onChange={(event) => {
        const name = event.target.value as Legacy;
        setSteps((items) => items.map((item) => item.id === id ? { ...item, name } : item));
      }}>{legacy.map((tool) => <option key={tool} value={tool}>{operations[tool]}</option>)}</select></label>
      <LegacySettings name={name} prefix={id + "-"} />
      <div className="row-actions">
        <button className="button secondary" type="button" disabled={index === 0} aria-label={`Move step ${index + 1} up`}
          onClick={() => move(index, -1)}>Up</button>
        <button className="button secondary" type="button" disabled={index === steps.length - 1} aria-label={`Move step ${index + 1} down`}
          onClick={() => move(index, 1)}>Down</button>
        <button className="text-button" type="button" disabled={steps.length === 1} aria-label={`Remove step ${index + 1}`}
          onClick={() => setSteps((items) => items.filter((item) => item.id !== id))}>Remove</button>
      </div>
    </fieldset>)}
    <button className="button secondary" type="button" disabled={steps.length === 4} onClick={() => {
      setSteps((items) => [...items, { id: next, name: "grayscale" }]);
      setNext(next + 1);
    }}>Add step</button>
    <p className="hint">Each step uses the previous step’s output. Conversion steps must match the format at that point.</p>
  </div>;
}

function LegacySettings({ name, prefix = "" }: { name: Legacy; prefix?: string }) {
  if (name === "resize") return <Dimensions prefix={prefix} />;
  if (name === "compress") return <Quality initial={75} prefix={prefix} />;
  return null;
}

export function ToolSettings({ tool }: { tool: Tool }) {
  if (tool === "smart_fit" || tool === "smart_compress") return <SmartSettings fit={tool === "smart_fit"} />;
  if (tool === "creator_studio") return <CreatorSettings />;
  if (tool === "workflow") return <WorkflowSettings />;
  return <LegacySettings name={tool} />;
}

export function operationFrom(form: FormData, name: Tool) {
  const string = (key: string) => String(form.get(key) ?? "");
  const number = (key: string) => string(key) ? Number(string(key)) : undefined;
  const resize = (prefix: string) => {
    const width = number(prefix + "width");
    const height = number(prefix + "height");
    if (width === undefined && height === undefined) throw new Error("Enter a width or height for every resize operation.");
    return { width, height };
  };
  function legacySpec(tool: Tool, prefix = "") {
    return { name: tool, ...(tool === "resize" ? resize(prefix) : {}),
      ...(tool === "compress" ? { quality: number(prefix + "quality") } : {}) };
  }
  function fitSpec(prefix = "") {
    const fit = string(prefix + "fit") || "contain";
    const width = number(prefix + "width");
    const height = number(prefix + "height");
    if (fit !== "contain" && width && height && width * height > 8_000_000)
      throw new Error("Exact output dimensions must fit within 8 megapixels.");
    return { format: string(prefix + "format"), fit, width, height };
  }
  if (name === "creator_studio") return { name, presets: form.getAll("output").map((id) => {
    const prefix = id + "-";
    const label = string(prefix + "label").trim();
    if (!label) throw new Error("Name each Creator Studio output.");
    return { label, ...fitSpec(prefix) };
  }) };
  if (name === "workflow") return { name, steps: form.getAll("step").map((id) => legacySpec(string(id + "-name") as Tool, id + "-")) };
  if (name === "smart_fit" || name === "smart_compress") {
    const quality = number("quality");
    const min_quality = number("min_quality");
    const target = number("target");
    if (quality !== undefined && min_quality !== undefined && min_quality > quality)
      throw new Error("Minimum quality must be at or below maximum quality.");
    return { name, ...fitSpec(), quality, min_quality, target_bytes: target === undefined ? undefined : Math.round(target * 1024) };
  }
  return legacySpec(name);
}
