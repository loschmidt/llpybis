package cz.loschmidt.openbis.llpybis;

import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;

/**
 * The reflected shape of one openBIS DTO class.
 *
 * <p>{@code jsonType} is the wire discriminator from {@code @JsonObject}, e.g.
 * {@code as.dto.sample.Sample}. {@code fields} maps a field name to its declared Java type name,
 * which is what lets the Python client decide whether a bare integer in the JSON is an object
 * back-reference or a genuine number.
 */
public class TypeModel
{
    public final String javaName;

    public final String jsonType;

    public final String pythonName;

    public String superJavaName;

    /**
     * {@code @JsonObject} interfaces this class implements. Java uses these as parameter types
     * ({@code executeCustomASService(ICustomASServiceId, …)}), so they must become Python base
     * classes or every such hint rejects the concrete argument.
     */
    public final java.util.List<String> interfaceJavaNames = new java.util.ArrayList<>();

    public final Map<String, String> fields = new LinkedHashMap<>();

    /**
     * Fluent builders: method name -> declared return type ({@code void} terminates a chain).
     * Sorted, because {@code Class.getMethods()} has no defined order and the emitted file must
     * be byte-stable across runs.
     */
    public final Map<String, String> builders = new java.util.TreeMap<>();

    /**
     * Builders that take an argument, e.g. {@code withProperty(String propertyName)}. Maps method
     * name -> the single parameter's declared type. Dropping the parameter would make the
     * property code unsettable through the fluent API.
     */
    public final Map<String, String> builderArgs = new java.util.TreeMap<>();

    public final Set<String> enumConstants = new LinkedHashSet<>();

    /**
     * Fields whose name is also a method name on the same class ({@code freeze} the field vs
     * {@code freeze()} the method). Java allows both; in Python one shadows the other, so the
     * method keeps the name and the field is stored under an escaped attribute.
     */
    public final java.util.Set<String> shadowedFields = new java.util.TreeSet<>();

    /** Number of Java type parameters, so the Python class can declare itself Generic. */
    public int typeParameterCount;

    /**
     * Fields Java initializes inline ({@code private IdListUpdateValue parentIds = new …}).
     * Maps field name -> Python class to construct, so {@code update.getParentIds().add(…)} works
     * rather than failing on {@code None}.
     */
    public final Map<String, String> defaults = new LinkedHashMap<>();

    /**
     * Fields whose default is a constant rather than a constructed object, emitted as a Python
     * literal. Notably {@code fieldType}, which Java sets from a package-private constructor
     * ({@code SearchFieldType.PROPERTY}) and the server relies on to interpret a criterion.
     */
    public final Map<String, String> constantDefaults = new LinkedHashMap<>();

    /** {@code static final String} constants of the class and its superclasses, by name. */
    public final Map<String, String> stringConstants = new java.util.TreeMap<>();

    public TypeModel(String javaName, String jsonType, String pythonName)
    {
        this.javaName = javaName;
        this.jsonType = jsonType;
        this.pythonName = pythonName;
    }
}
