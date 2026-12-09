package cz.loschmidt.openbis.llpybis;

import java.util.List;

/**
 * What a Java method actually does, recognised from its body.
 *
 * <p>Reflection gives signatures but not behaviour, and inferring behaviour from a method's *name*
 * is what produced a string of wrong emissions (an operator method treated as a criterion factory,
 * a property builder that dropped the code it applies to). The generator therefore reads each body
 * and classifies it; an unrecognised shape fails the build rather than being guessed at.
 */
public class MethodBody
{
    public enum Kind
    {
        /** {@code return this.field;} */
        GETTER,
        /** {@code return false;} / {@code return null;} — a fixed answer, not a field. */
        CONSTANT,
        /** {@code this.field = value;} */
        SETTER,
        /** A setter assigning several fields, e.g. {@code value = v; isModified = true;}. */
        MULTI_SETTER,
        /** Throws {@code NotFetchedException} unless the fetch options requested the field. */
        GUARDED_GETTER,
        /** {@code if (f == null) { f = new T(); } return f;} — a fetch option. */
        LAZY_INIT,
        /** {@code return with(new T());} — appends a search criterion and returns it. */
        ADD_CRITERION,
        /**
         * {@code with(new T()); return this;} — appends a criterion but chains on the owner, as
         * the {@code without*} search methods do.
         */
        ADD_CRITERION_FLUENT,
        /** {@code setFieldValue(new SomeValue(x));} — a terminal comparison. */
        SET_FIELD_VALUE,
        /** {@code this.operator = OR; return this;} */
        SET_OPERATOR,
        /** {@code return field != null;} — whether a fetch option was requested. */
        HAS_CHECK,
        /** {@code this.field.setValue(x);} — marks a FieldUpdateValue modified. */
        FIELD_UPDATE_SET,
        /**
         * One or more {@code field.method(args);} calls, optionally followed by
         * {@code return this;} — e.g. {@code parentAnnotations.put(key, value); return this;}.
         * The calls are held in {@link #target}, separated by {@code ;}.
         */
        FIELD_CALL,
        /**
         * {@code return field.method(args);} — a call forwarded to a field whose result is
         * returned, e.g. {@code return delegate.withCode();}. The call is held in
         * {@link #target} as {@code field.method(args)}.
         */
        FIELD_CALL_RETURN,
        /** {@code return field = fetchOptions;} — assigns sub-options and returns them. */
        ASSIGN_AND_RETURN,
        /**
         * {@code if (f == null) { f = new HashMap<>(); } f.put(k, v);} — a Java collection
         * created on first use; {@link #constructedType} is the collection class and
         * {@link #target} the method ({@code put} or {@code add}).
         */
        LAZY_COLLECTION_CALL,
        /** A single call to another method of the same object, or to super. */
        DELEGATION,
        /** Recognised, but deliberately not ported (toString/equals/hashCode). */
        SKIP,
        /** Not recognised — the generator reports these and fails. */
        UNKNOWN,
    }

    public final Kind kind;

    /** Field the method reads, writes or lazily creates. */
    public final String field;

    /** Type constructed by LAZY_INIT, ADD_CRITERION or SET_FIELD_VALUE. */
    public final String constructedType;

    /** Target of a DELEGATION, or the operator constant of SET_OPERATOR. */
    public final String target;

    /** Raw body lines, kept so an UNKNOWN can be reported usefully. */
    public final List<String> lines;

    /** Declared parameter names, so an UNKNOWN stub keeps the real signature. */
    public List<String> paramNames = List.of();

    /** A MULTI_SETTER or LAZY_COLLECTION_CALL ending in {@code return this;}. */
    public boolean fluent;

    /** A DELEGATION that returns the delegate's result. */
    public boolean returns;

    /** Arguments of a DELEGATION or LAZY_COLLECTION_CALL as written; null if they nest calls. */
    public List<String> args = List.of();

    /** Class the method was found on, for the stub's pointer back to the Java source. */
    public String declaringClass = "";

    public MethodBody(Kind kind, String field, String constructedType, String target,
            List<String> lines)
    {
        this.kind = kind;
        this.field = field;
        this.constructedType = constructedType;
        this.target = target;
        this.lines = lines;
    }

    public static MethodBody of(Kind kind)
    {
        return new MethodBody(kind, null, null, null, List.of());
    }

    @Override
    public String toString()
    {
        return kind + (field != null ? "(" + field + ")" : "");
    }
}
