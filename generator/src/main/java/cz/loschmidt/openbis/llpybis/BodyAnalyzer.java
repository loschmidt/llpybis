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

    /**
     * {@code if (f == null) { f = new HashMap<>(); } f.put(k, v); [return this;]} — a Java
     * collection created on first use and added to.
     */
    private static final Pattern LAZY_COLLECTION_CALL = Pattern.compile(
            "^if\\s*\\(\\s*(\\w+)\\s*==\\s*null\\s*\\)\\s*\\{\\s*\\1\\s*=\\s*new\\s+"
                    + "(HashMap|LinkedHashMap|TreeMap|HashSet|LinkedHashSet|TreeSet|ArrayList|LinkedList)"
                    + "(?:<[\\w\\s,]*>)?\\(\\);\\s*\\}\\s*\\1\\.(put|add)\\(([\\w\\s,]*)\\);"
                    + "(\\s*return this;)?$");

    /** {@code fieldValue = new StringMatchesValue(string);} — the field form of setFieldValue. */
    private static final Pattern ASSIGN_FIELD_VALUE = Pattern.compile(
            "^(?:this\\.)?fieldValue\\s*=\\s*new\\s+(\\w+)\\s*\\(\\s*\\w+\\s*\\);$");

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

    /**
     * A call to another method of the object, or to super, optionally returning its result
     * through a cast: {@code return (String) getProperty(propertyName);}.
     */
    private static final Pattern DELEGATION = Pattern.compile(
            "^(return\\s+)?(?:\\(\\w+\\)\\s*)?((?:super\\.)?\\w+)\\s*\\(([^;]*)\\);$");

    /** Methods {@link Kind#SKIP} leaves unported; a body that only forwards to one is skipped too. */
    private static final java.util.Set<String> UNPORTED = java.util.Set.of(
            "toString", "hashCode", "equals");

    private static final Pattern HAS_CHECK = Pattern.compile(
            "^return\\s+(?:this\\.)?(\\w+)\\s*!=\\s*null;$");

    private static final Pattern ASSIGN_AND_RETURN = Pattern.compile(
            "^return\\s+(?:this\\.)?(\\w+)\\s*=\\s*\\w+;$");

    /** {@code this.spaceId.setValue(spaceId);} — a FieldUpdateValue setter. */
    private static final Pattern FIELD_UPDATE_SET = Pattern.compile(
            "^(?:this\\.)?(\\w+)\\.setValue\\(\\w+\\);$");

    /** {@code this.value = value;} / {@code this.isModified = true;} */
    private static final Pattern MULTI_ASSIGN = Pattern.compile(
            "^(?:this\\.)?(\\w+)\\s*=\\s*([\\w\\.]+|new\\s+\\w+\\(\\));$");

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
            List<String> params = parseParamNames(m.group(2));
            MethodBody body = classify(name, lines, params);
            body.paramNames = params;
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

    private MethodBody classify(String name, List<String> lines, List<String> params)
    {
        String joined = String.join(" ", lines);

        if (name.equals("toString") || name.equals("hashCode") || name.equals("equals")
                || name.equals("createBuilder") || name.equals("toObjectToString")
                || name.equals("getFetchOptionsStringBuilder")
                || TO_STRING_BUILDER.matcher(joined).find()
                || joined.equals("return serialVersionUID;"))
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

        Matcher collection = LAZY_COLLECTION_CALL.matcher(joined);
        if (collection.matches())
        {
            List<String> args = splitArguments(collection.group(4));
            if (args != null && params.containsAll(args))
            {
                MethodBody out = new MethodBody(MethodBody.Kind.LAZY_COLLECTION_CALL,
                        collection.group(1), collection.group(2), collection.group(3), lines);
                out.args = args;
                out.fluent = collection.group(5) != null;
                return out;
            }
        }

        Matcher fieldValue = ASSIGN_FIELD_VALUE.matcher(joined);
        if (fieldValue.matches())
        {
            return new MethodBody(MethodBody.Kind.SET_FIELD_VALUE, null, fieldValue.group(1), null,
                    lines);
        }

        // The whole body, so a local variable created on demand (getOrCreateSorting) is not
        // mistaken for a lazily created field.
        Matcher lazy = LAZY_INIT.matcher(joined);
        if (lazy.lookingAt() && joined.matches(
                "^if\\s*\\(\\s*(?:this\\.)?(\\w+)\\s*==\\s*null\\s*\\)\\s*\\{\\s*(?:this\\.)?\\1\\s*=\\s*"
                        + "new\\s+[\\w<>]+\\s*\\([^;]*\\);\\s*\\}\\s*return\\s+(?:this\\.)?\\1;$"))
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

        // Field assignments, optionally fluent: FieldUpdateValue.setValue also flips isModified,
        // which the server gates the whole update on; withWildcards() is `useWildcards = true;
        // return this;`. A lone `this.x = y;` stays a plain SETTER below.
        MethodBody assignments = assignments(lines, params);
        if (assignments != null)
        {
            return assignments;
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

        if (lines.size() == 1 && lines.get(0).matches("^(?:return\\s+)?super\\..*"))
        {
            MethodBody superCall = delegation(lines);
            if (superCall != null)
            {
                return superCall;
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
            MethodBody delegate = delegation(lines);
            if (delegate != null)
            {
                return delegate;
            }
        }

        return new MethodBody(MethodBody.Kind.UNKNOWN, null, null, null, lines);
    }

    /**
     * A body made only of field assignments, optionally ending in {@code return this;}. Each
     * right-hand side must be a parameter, a literal or a no-argument {@code new T()}; anything
     * else is left for UNKNOWN. Assignments are held in {@code target} as {@code field=rhs,...}.
     */
    private static MethodBody assignments(List<String> lines, List<String> params)
    {
        boolean fluent = lines.size() > 1 && lines.get(lines.size() - 1).equals("return this;");
        List<String> body = fluent ? lines.subList(0, lines.size() - 1) : lines;
        if (body.isEmpty() || (!fluent && body.size() == 1 && PLAIN_SETTER.matcher(body.get(0)).matches()))
        {
            return null;
        }
        List<String> assigns = new ArrayList<>();
        for (String line : body)
        {
            Matcher a = MULTI_ASSIGN.matcher(line);
            if (!a.matches())
            {
                return null;
            }
            String rhs = a.group(2);
            if (!JAVA_LITERALS.contains(rhs) && !params.contains(rhs) && !rhs.startsWith("new"))
            {
                return null;
            }
            assigns.add(a.group(1) + "=" + rhs.replaceAll("^new\\s+(\\w+)\\(\\)$", "new:$1"));
        }
        MethodBody out = new MethodBody(MethodBody.Kind.MULTI_SETTER, null, null,
                String.join(",", assigns), lines);
        out.fluent = fluent;
        return out;
    }

    /** A single call to another method of the object, or SKIP if it forwards to an unported one. */
    private static MethodBody delegation(List<String> lines)
    {
        Matcher d = DELEGATION.matcher(lines.get(0));
        if (!d.matches())
        {
            return null;
        }
        String target = d.group(2);
        if (UNPORTED.contains(target))
        {
            return MethodBody.of(MethodBody.Kind.SKIP);
        }
        MethodBody out = new MethodBody(MethodBody.Kind.DELEGATION, null, null, target, lines);
        out.returns = d.group(1) != null;
        out.args = splitArguments(d.group(3));
        return out;
    }

    /** Top-level comma-separated arguments; null if they nest calls, which is not a port. */
    private static List<String> splitArguments(String args)
    {
        List<String> out = new ArrayList<>();
        if (args.isBlank())
        {
            return out;
        }
        if (args.contains("(") || args.contains(")"))
        {
            return null;
        }
        for (String a : args.split(","))
        {
            out.add(a.strip());
        }
        return out;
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
