package cz.loschmidt.openbis.llpybis;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Reads the openBIS Java DTO sources and classifies every public method body.
 *
 * <p>The generator ports behaviour rather than inventing it: each body is matched against the
 * shapes the DTOs actually use, and anything unrecognised is reported so it cannot be silently
 * guessed at. Keyed by {@code SimpleClassName#methodName}.
 */
public class BodyAnalyzer
{
    private static final Pattern METHOD = Pattern.compile(
            "\\n    (?:public|protected)\\s+(?:final\\s+|static\\s+|synchronized\\s+)*"
                    + "[\\w<>\\[\\],\\s\\.\\?]+?\\s+(\\w+)\\s*\\(([^)]*)\\)"
                    + "(?:\\s*throws [\\w,\\s\\.]+)?\\s*\\{(.*?)\\n    \\}",
            Pattern.DOTALL);

    /** Some classes test {@code fetchOptions} directly rather than through {@code getFetchOptions()}. */
    private static final Pattern GUARDED = Pattern.compile(
            "(?:getFetchOptions\\(\\)|fetchOptions)\\s*!=\\s*null\\s*&&\\s*"
                    + "(?:getFetchOptions\\(\\)|fetchOptions)\\.has(\\w+)\\(\\)");

    private static final Pattern LAZY_INIT = Pattern.compile(
            "if\\s*\\(\\s*(\\w+)\\s*==\\s*null\\s*\\)\\s*\\{\\s*\\1\\s*=\\s*new\\s+([\\w<>]+)\\s*\\(");

    private static final Pattern ADD_CRITERION = Pattern.compile(
            "return\\s+with\\s*\\(\\s*new\\s+([\\w<>]+)\\s*\\(");

    /**
     * {@code with(new NoSampleContainerSearchCriteria()); return (T) this;} — the {@code without*}
     * search methods add a criterion but chain on the owner rather than on the new criterion.
     */
    private static final Pattern ADD_CRITERION_FLUENT = Pattern.compile(
            "^with\\s*\\(\\s*new\\s+([\\w<>]+)\\s*\\(\\s*\\)\\s*\\);$");

    private static final Pattern SET_FIELD_VALUE = Pattern.compile(
            "setFieldValue\\s*\\(\\s*new\\s+(\\w+)\\s*\\(");

    /** {@code return this.field;} — a bare literal is a constant, not a field read. */
    private static final Pattern PLAIN_GETTER = Pattern.compile("^return\\s+(?:this\\.)?(\\w+);$");

    private static final java.util.Set<String> JAVA_LITERALS =
            java.util.Set.of("true", "false", "null");

    private static final Pattern PLAIN_SETTER = Pattern.compile("^this\\.(\\w+)\\s*=\\s*\\w+;$");

    /** Either a direct assignment or a delegation to {@code withOperator(SearchOperator.X)}. */
    private static final Pattern OPERATOR = Pattern.compile(
            "(?:(?:this\\.)?operator\\s*=\\s*|withOperator\\s*\\(\\s*)SearchOperator\\.(\\w+)");

    private static final Pattern DELEGATION = Pattern.compile(
            "^(?:return\\s+)?((?:super\\.)?\\w+)\\s*\\([^;]*\\);$");

    private static final Pattern HAS_CHECK = Pattern.compile(
            "^return\\s+(?:this\\.)?(\\w+)\\s*!=\\s*null;$");

    private static final Pattern ASSIGN_AND_RETURN = Pattern.compile(
            "^return\\s+(?:this\\.)?(\\w+)\\s*=\\s*\\w+;$");

    /** {@code this.spaceId.setValue(spaceId);} — a FieldUpdateValue setter. */
    private static final Pattern FIELD_UPDATE_SET = Pattern.compile(
            "^(?:this\\.)?(\\w+)\\.setValue\\(\\w+\\);$");

    /** {@code this.value = value;} / {@code this.isModified = true;} */
    private static final Pattern MULTI_ASSIGN = Pattern.compile(
            "^(?:this\\.)?(\\w+)\\s*=\\s*([\\w\\.]+);$");

    /**
     * {@code parentAnnotations.put(key, value);} — a call forwarded to a field. Each argument is a
     * plain name or a no-arg read through one ({@code relationship.getChildAnnotations()}); a body
     * that constructs or computes an argument stays UNKNOWN rather than being half-translated.
     */
    private static final Pattern FIELD_CALL = Pattern.compile(
            "^(?:this\\.)?(\\w+)\\.(\\w+)\\("
                    + "((?:\\w+(?:\\.\\w+\\(\\))?(?:\\s*,\\s*\\w+(?:\\.\\w+\\(\\))?)*)?)\\);$");

    /** {@code return delegate.withCode();} — the result of a forwarded call is returned. */
    private static final Pattern FIELD_CALL_RETURN = Pattern.compile(
            "^return\\s+(?:this\\.)?((\\w+)\\.\\w+\\("
                    + "(?:\\w+(?:\\.\\w+\\(\\))?(?:\\s*,\\s*\\w+(?:\\.\\w+\\(\\))?)*)?\\))\\s*;$");

    /** toString/debug machinery, deliberately not ported. */
    private static final Pattern TO_STRING_BUILDER = Pattern.compile(
            "^(?:FetchOptionsToStringBuilder|SearchCriteriaToStringBuilder|ObjectToString)\\b");

    private final Map<String, MethodBody> bodies = new HashMap<>();

    private final List<String> unknown = new ArrayList<>();

    public BodyAnalyzer(Path... sourceRoots) throws IOException
    {
        boolean any = false;
        for (Path sourceRoot : sourceRoots)
        {
            if (!Files.isDirectory(sourceRoot))
            {
                continue;
            }
            any = true;
            try (var paths = Files.walk(sourceRoot))
            {
                for (Path p : paths.filter(x -> x.toString().endsWith(".java")).sorted().toList())
                {
                    analyze(p);
                }
            }
        }
        if (!any)
        {
            throw new IOException("DTO sources not found: " + java.util.Arrays.toString(sourceRoots));
        }
    }

    public MethodBody get(String className, String methodName)
    {
        return bodies.get(className + "#" + methodName);
    }

    /** Every analysed method of one class, keyed by method name and sorted for stable output. */
    public Map<String, MethodBody> forClass(String className)
    {
        String prefix = className + "#";
        Map<String, MethodBody> out = new java.util.TreeMap<>();
        for (Map.Entry<String, MethodBody> e : bodies.entrySet())
        {
            if (e.getKey().startsWith(prefix))
            {
                out.put(e.getKey().substring(prefix.length()), e.getValue());
            }
        }
        return out;
    }

    /** Methods whose shape the generator does not recognise. */
    public List<String> unknownMethods()
    {
        return unknown;
    }

    public int size()
    {
        return bodies.size();
    }

    private void analyze(Path file) throws IOException
    {
        String src = Files.readString(file, StandardCharsets.UTF_8);
        String className = file.getFileName().toString().replace(".java", "");
        Matcher m = METHOD.matcher(src);
        while (m.find())
        {
            String name = m.group(1);
            List<String> lines = new ArrayList<>();
            for (String line : m.group(3).strip().split("\n"))
            {
                String t = line.strip();
                if (!t.isEmpty() && !t.startsWith("//"))
                {
                    lines.add(t);
                }
            }
            if (lines.isEmpty())
            {
                continue;
            }
            MethodBody body = classify(name, lines);
            body.paramNames = parseParamNames(m.group(2));
            body.declaringClass = className;
            // Overloads differ by argument type and wrap the value differently:
            // thatIsLaterThanOrEqualTo(Date) -> DateObjectLaterThanOrEqualToValue,
            // (String) -> DateLaterThanOrEqualToValue. Python passes strings, so the String
            // overload must win over one seen earlier.
            String key = className + "#" + name;
            boolean takesString = m.group(2).contains("String");
            if (takesString || !bodies.containsKey(key))
            {
                bodies.put(key, body);
            }
            if (body.kind == MethodBody.Kind.UNKNOWN)
            {
                unknown.add(className + "#" + name + "  " + String.join(" ", lines));
            }
        }
    }

    private MethodBody classify(String name, List<String> lines)
    {
        String joined = String.join(" ", lines);

        if (name.equals("toString") || name.equals("hashCode") || name.equals("equals")
                || name.equals("createBuilder") || name.equals("toObjectToString")
                || name.equals("getFetchOptionsStringBuilder")
                || TO_STRING_BUILDER.matcher(joined).find())
        {
            return MethodBody.of(MethodBody.Kind.SKIP);
        }

        Matcher guarded = GUARDED.matcher(joined);
        if (guarded.find() && joined.contains("NotFetchedException"))
        {
            String field = extractReturnedField(lines);
            return new MethodBody(MethodBody.Kind.GUARDED_GETTER, field,
                    null, guarded.group(1), lines);
        }

        Matcher lazy = LAZY_INIT.matcher(joined);
        if (lazy.find())
        {
            return new MethodBody(MethodBody.Kind.LAZY_INIT, lazy.group(1),
                    stripGenerics(lazy.group(2)), null, lines);
        }

        Matcher criterion = ADD_CRITERION.matcher(joined);
        if (criterion.find())
        {
            return new MethodBody(MethodBody.Kind.ADD_CRITERION, null,
                    stripGenerics(criterion.group(1)), null, lines);
        }

        Matcher value = SET_FIELD_VALUE.matcher(joined);
        if (value.find())
        {
            return new MethodBody(MethodBody.Kind.SET_FIELD_VALUE, null, value.group(1), null,
                    lines);
        }

        Matcher operator = OPERATOR.matcher(joined);
        if (operator.find())
        {
            return new MethodBody(MethodBody.Kind.SET_OPERATOR, null, null, operator.group(1),
                    lines);
        }

        // A setter that assigns more than one field: FieldUpdateValue.setValue also flips
        // isModified, which the server gates the whole update on.
        if (lines.size() > 1 && lines.stream().allMatch(l -> MULTI_ASSIGN.matcher(l).matches()))
        {
            List<String> assigns = new ArrayList<>();
            for (String line : lines)
            {
                Matcher a = MULTI_ASSIGN.matcher(line);
                if (a.matches())
                {
                    assigns.add(a.group(1) + "=" + a.group(2));
                }
            }
            return new MethodBody(MethodBody.Kind.MULTI_SETTER, null, null,
                    String.join(",", assigns), lines);
        }

        // A criterion added as a statement, chaining on the owner: SampleSearchCriteria's
        // withoutContainer and friends. Must precede the generic call rules below.
        if (lines.size() == 2 && lines.get(1).matches("return\\s+(?:\\(\\w+\\)\\s*)?this;"))
        {
            Matcher fluentCriterion = ADD_CRITERION_FLUENT.matcher(lines.get(0));
            if (fluentCriterion.matches())
            {
                return new MethodBody(MethodBody.Kind.ADD_CRITERION_FLUENT, null,
                        stripGenerics(fluentCriterion.group(1)), null, lines);
            }
        }

        // Calls forwarded to a field, e.g. RelationshipUpdate.addParentAnnotation. A trailing
        // "return this;" is the fluent convention and carries no extra behaviour.
        List<String> calls = fieldCalls(lines);
        if (calls != null)
        {
            Matcher first = FIELD_CALL.matcher(calls.get(0) + ";");
            first.matches();
            return new MethodBody(MethodBody.Kind.FIELD_CALL, first.group(1), null,
                    String.join(";", calls), lines);
        }

        if (lines.size() == 1)
        {
            Matcher fieldUpdate = FIELD_UPDATE_SET.matcher(lines.get(0));
            if (fieldUpdate.matches())
            {
                return new MethodBody(MethodBody.Kind.FIELD_UPDATE_SET, fieldUpdate.group(1),
                        null, null, lines);
            }
            Matcher has = HAS_CHECK.matcher(lines.get(0));
            if (has.matches())
            {
                return new MethodBody(MethodBody.Kind.HAS_CHECK, has.group(1), null, null, lines);
            }
            Matcher assign = ASSIGN_AND_RETURN.matcher(lines.get(0));
            if (assign.matches())
            {
                return new MethodBody(MethodBody.Kind.ASSIGN_AND_RETURN, assign.group(1), null,
                        null, lines);
            }
            Matcher getter = PLAIN_GETTER.matcher(lines.get(0));
            if (getter.matches())
            {
                if (JAVA_LITERALS.contains(getter.group(1)))
                {
                    return new MethodBody(MethodBody.Kind.CONSTANT, null, null,
                            getter.group(1), lines);
                }
                return new MethodBody(MethodBody.Kind.GETTER, getter.group(1), null, null, lines);
            }
            Matcher setter = PLAIN_SETTER.matcher(lines.get(0));
            if (setter.matches())
            {
                return new MethodBody(MethodBody.Kind.SETTER, setter.group(1), null, null, lines);
            }
            Matcher returned = FIELD_CALL_RETURN.matcher(lines.get(0));
            if (returned.matches())
            {
                return new MethodBody(MethodBody.Kind.FIELD_CALL_RETURN, returned.group(2), null,
                        returned.group(1), lines);
            }
            Matcher delegate = DELEGATION.matcher(lines.get(0));
            if (delegate.matches())
            {
                return new MethodBody(MethodBody.Kind.DELEGATION, null, null, delegate.group(1),
                        lines);
            }
        }

        return new MethodBody(MethodBody.Kind.UNKNOWN, null, null, null, lines);
    }

    /**
     * The {@code field.method(args);} statements of a body, or null if it is not that shape.
     *
     * <p>A trailing {@code return this;} is allowed and dropped. A single {@code setValue} call is
     * rejected, so {@link MethodBody.Kind#FIELD_UPDATE_SET} keeps its more specific handling.
     */
    private static List<String> fieldCalls(List<String> lines)
    {
        List<String> calls = new ArrayList<>();
        for (int i = 0; i < lines.size(); i++)
        {
            String line = lines.get(i);
            if (i == lines.size() - 1 && line.equals("return this;"))
            {
                break;
            }
            Matcher call = FIELD_CALL.matcher(line);
            if (!call.matches())
            {
                return null;
            }
            // Stored without the statement terminator, which is what joins them in `target`.
            calls.add(line.substring(0, line.length() - 1));
        }
        if (calls.isEmpty())
        {
            return null;
        }
        if (calls.size() == 1 && FIELD_UPDATE_SET.matcher(calls.get(0) + ";").matches())
        {
            return null;
        }
        return calls;
    }

    /** Parameter names from a Java signature, so a stub can keep the real arity. */
    private static List<String> parseParamNames(String params)
    {
        List<String> names = new ArrayList<>();
        if (params == null || params.isBlank())
        {
            return names;
        }
        for (String part : params.split(","))
        {
            String[] words = part.strip().replace("final ", "").split("\\s+");
            if (words.length >= 2)
            {
                names.add(words[words.length - 1].replace("...", ""));
            }
        }
        return names;
    }

    /** The field a guarded getter returns on the happy path. */
    private String extractReturnedField(List<String> lines)
    {
        for (String line : lines)
        {
            Matcher m = PLAIN_GETTER.matcher(line);
            if (m.matches() && !JAVA_LITERALS.contains(m.group(1)))
            {
                return m.group(1);
            }
        }
        return null;
    }

    private static String stripGenerics(String type)
    {
        int lt = type.indexOf('<');
        return lt >= 0 ? type.substring(0, lt) : type;
    }
}
