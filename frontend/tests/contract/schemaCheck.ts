// SPDX-License-Identifier: AGPL-3.0-only
// A small JSON Schema checker for the subset pydantic emits for the slice parameter models: type (one or
// several), enum, const, anyOf, $ref to #/$defs, minimum / maximum, minLength / maxLength, items / maxItems,
// properties / required / additionalProperties. A key the schema does not declare is always reported, also
// where the API would ignore it rather than refuse it: the form sent something that does nothing.

type Schema = Record<string, unknown>;

export function checkAgainst(schema: Schema, value: unknown, root: Schema = schema, path = "$"): string[] {
  if (typeof schema.$ref === "string") {
    const name = schema.$ref.replace(/^#\/\$defs\//, "");
    const target = (root.$defs as Record<string, Schema> | undefined)?.[name];
    return target ? checkAgainst(target, value, root, path) : [`${path}: unknown $ref ${schema.$ref}`];
  }
  if (Array.isArray(schema.anyOf)) {
    const branches = (schema.anyOf as Schema[]).map((s) => checkAgainst(s, value, root, path));
    return branches.some((errs) => errs.length === 0) ? [] : [`${path}: matches no allowed form (${branches.flat().join("; ")})`];
  }
  const errors: string[] = [];
  const types = schema.type === undefined ? [] : Array.isArray(schema.type) ? schema.type : [schema.type];
  if (types.length && !types.some((t) => isType(t as string, value))) {
    return [`${path}: ${JSON.stringify(value)} is not ${types.join(" or ")}`];
  }
  if (Array.isArray(schema.enum) && !schema.enum.some((e) => e === value)) {
    errors.push(`${path}: ${JSON.stringify(value)} is not one of ${JSON.stringify(schema.enum)}`);
  }
  if ("const" in schema && schema.const !== value) errors.push(`${path}: must be ${JSON.stringify(schema.const)}`);
  if (typeof value === "number") {
    if (typeof schema.minimum === "number" && value < schema.minimum) errors.push(`${path}: ${value} < ${schema.minimum}`);
    if (typeof schema.maximum === "number" && value > schema.maximum) errors.push(`${path}: ${value} > ${schema.maximum}`);
  }
  if (typeof value === "string") {
    if (typeof schema.minLength === "number" && value.length < schema.minLength) errors.push(`${path}: shorter than ${schema.minLength}`);
    if (typeof schema.maxLength === "number" && value.length > schema.maxLength) errors.push(`${path}: longer than ${schema.maxLength}`);
  }
  if (Array.isArray(value)) {
    if (typeof schema.maxItems === "number" && value.length > schema.maxItems) errors.push(`${path}: more than ${schema.maxItems} items`);
    if (schema.items && typeof schema.items === "object") {
      value.forEach((item, i) => errors.push(...checkAgainst(schema.items as Schema, item, root, `${path}[${i}]`)));
    }
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const props = (schema.properties ?? {}) as Record<string, Schema>;
    for (const req of (schema.required as string[] | undefined) ?? []) {
      if (!(req in value)) errors.push(`${path}: missing required ${req}`);
    }
    for (const [k, v] of Object.entries(value)) {
      if (!(k in props)) errors.push(`${path}: ${k} is not a parameter of this slice`);
      else errors.push(...checkAgainst(props[k], v, root, `${path}.${k}`));
    }
  }
  return errors;
}

function isType(t: string, value: unknown): boolean {
  switch (t) {
    case "integer":
      return typeof value === "number" && Number.isInteger(value);
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "string":
      return typeof value === "string";
    case "boolean":
      return typeof value === "boolean";
    case "null":
      return value === null;
    case "array":
      return Array.isArray(value);
    case "object":
      return typeof value === "object" && value !== null && !Array.isArray(value);
    default:
      return false;
  }
}
