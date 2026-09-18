package cz.loschmidt.openbis.llpybis;

import java.util.Map;

/** Java type name -> Python name, and the Java/Python type mapping used by the emitter. */
public final class Naming
{
    private static final String AS_DTO = "ch.ethz.sis.openbis.generic.asapi.v3.dto.";

    private static final String DSS_DTO = "ch.ethz.sis.openbis.generic.dssapi.v3.dto.";

    /**
     * Two simple names occur in both the AS and DSS trees (or twice within AS). Upstream's
     * TypeScript build disambiguates these via {@code customTypeNaming}; use the same names so the
     * Python and TypeScript clients agree.
     */
    private static final Map<String, String> EXPLICIT = Map.of(
            "ch.ethz.sis.openbis.generic.asapi.v3.dto.pat.search.PersonalAccessTokenSessionNameSearchCriteria",
            "PatSearchPersonalAccessTokenSessionNameSearchCriteria",
            "ch.ethz.sis.openbis.generic.asapi.v3.dto.session.search.PersonalAccessTokenSessionNameSearchCriteria",
            "SessionSearchPersonalAccessTokenSessionNameSearchCriteria",
            "ch.ethz.sis.openbis.generic.asapi.v3.dto.externaldms.search.ExternalDmsSearchCriteria",
            "ExternaldmsExternalDmsSearchCriteria",
            "ch.ethz.sis.openbis.generic.asapi.v3.dto.dataset.search.ExternalDmsSearchCriteria",
            "DatasetExternalDmsSearchCriteria",
            // Present in both the AS and DSS trees.
            "ch.ethz.sis.openbis.generic.dssapi.v3.dto.common.operation.IOperationResult",
            "DssIOperationResult",
            "ch.ethz.sis.openbis.generic.dssapi.v3.dto.service.execute.AbstractExecutionOptionsWithParameters",
            "DssAbstractExecutionOptionsWithParameters");

    /** Hard Python keywords; a field or method with one of these names must be escaped. */
    private static final java.util.Set<String> PYTHON_KEYWORDS = java.util.Set.of(
            "False",
            "None",
            "True",
            "and",
            "as",
            "assert",
            "async",
            "await",
            "break",
            "class",
            "continue",
            "def",
            "del",
            "elif",
            "else",
            "except",
            "finally",
            "for",
            "from",
            "global",
            "if",
            "import",
            "in",
            "is",
            "lambda",
            "nonlocal",
            "not",
            "or",
            "pass",
            "raise",
            "return",
            "try",
            "while",
            "with",
            "yield");

    private Naming()
    {
    }

    /**
     * Python attribute name for a wire field. Only hard keywords need escaping; the wire name is
     * preserved in the type table and remapped by the serializer.
     */
    public static String attr(String field)
    {
        return PYTHON_KEYWORDS.contains(field) ? field + "_" : field;
    }

    public static String pythonClassName(String javaName)
    {
        String name = javaName;
        // Python has no type parameters here: AbstractEntitySearchCriteria<ID> -> …SearchCriteria.
        int lt = name.indexOf('<');
        if (lt >= 0)
        {
            name = name.substring(0, lt);
        }
        String explicit = EXPLICIT.get(name);
        if (explicit != null)
        {
            return explicit;
        }
        name = name.substring(name.lastIndexOf('.') + 1);
        // A nested class arrives as Outer$Inner; Python has no '$' in identifiers and the inner
        // name is already unique here (ListUpdateValue$ListUpdateActionAdd).
        int dollar = name.lastIndexOf('$');
        return dollar >= 0 ? name.substring(dollar + 1) : name;
    }

    public static boolean isDto(String javaTypeName)
    {
        return javaTypeName.startsWith(AS_DTO) || javaTypeName.startsWith(DSS_DTO);
    }

    /** Strips generics/arrays to the innermost element type, e.g. {@code List<Sample>} -> Sample. */
    public static String elementType(String typeName)
    {
        String t = typeName;
        int lt = t.indexOf('<');
        if (lt >= 0)
        {
            t = t.substring(lt + 1, t.lastIndexOf('>'));
            // For a Map the value type is what can hold a reference.
            int depth = 0, split = -1;
            for (int i = 0; i < t.length(); i++)
            {
                char ch = t.charAt(i);
                if (ch == '<')
                {
                    depth++;
                } else if (ch == '>')
                {
                    depth--;
                } else if (ch == ',' && depth == 0)
                {
                    split = i;
                }
            }
            if (split >= 0)
            {
                t = t.substring(split + 1);
            }
        }
        return t.trim().replace("[]", "");
    }

    /**
     * Python type hint for a declared Java type.
     *
     * <p>Class names are emitted <em>unquoted</em>. The generated modules start with
     * {@code from __future__ import annotations}, so every annotation is already lazy and a
     * forward reference needs no quotes. Quoting the name instead would produce
     * {@code "Person" | None}, which is not a valid union — it breaks type checkers and
     * {@code typing.get_type_hints()} alike.
     */
    public static String pythonHint(String javaType)
    {
        String raw = javaType;
        boolean list = raw.startsWith("java.util.List") || raw.startsWith("java.util.Set")
                || raw.startsWith("java.util.Collection") || raw.endsWith("[]");
        boolean map = raw.startsWith("java.util.Map");
        // A generic DTO wrapper (SearchResult<Sample>) is itself a class - keep both parts.
        int lt = raw.indexOf('<');
        if (!list && !map && lt >= 0)
        {
            String outer = raw.substring(0, lt);
            if (isDto(outer))
            {
                String inner = elementType(raw);
                String innerHint = scalarHint(inner);
                if (innerHint == null)
                {
                    innerHint = isDto(inner) ? pythonClassName(inner) : "Any";
                }
                return pythonClassName(outer) + "[" + innerHint + "]";
            }
        }

        String element = elementType(raw);
        String base = scalarHint(element);
        if (base == null)
        {
            base = isDto(element) ? pythonClassName(element) : "Any";
        }
        if (map)
        {
            return "dict[str, " + base + "]";
        }
        return list ? "list[" + base + "]" : base;
    }

    private static String scalarHint(String t)
    {
        switch (t)
        {
            case "java.lang.String":
            case "java.lang.CharSequence":
                return "str";
            case "java.lang.Boolean":
            case "boolean":
                return "bool";
            case "java.lang.Integer":
            case "int":
            case "java.lang.Long":
            case "long":
            case "java.lang.Short":
            case "short":
                return "int";
            case "java.lang.Double":
            case "double":
            case "java.lang.Float":
            case "float":
                return "float";
            case "java.util.Date":
                return "datetime";
            case "java.io.Serializable":
            case "java.lang.Object":
                return "Any";
            case "void":
                return "None";
            default:
                return null;
        }
    }

    /** camelCase -> snake_case, for the legacy-friendly aliases. */
    public static String snake(String name)
    {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < name.length(); i++)
        {
            char c = name.charAt(i);
            if (Character.isUpperCase(c))
            {
                if (i > 0)
                {
                    sb.append('_');
                }
                sb.append(Character.toLowerCase(c));
            } else
            {
                sb.append(c);
            }
        }
        return sb.toString();
    }
}
