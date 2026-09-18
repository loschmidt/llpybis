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

    public final Map<String, String> fields = new LinkedHashMap<>();

    /**
     * Fluent builders: method name -> declared return type ({@code void} terminates a chain).
     * Sorted, because {@code Class.getMethods()} has no defined order and the emitted file must
     * be byte-stable across runs.
     */
    public final Map<String, String> builders = new java.util.TreeMap<>();

    public final Set<String> enumConstants = new LinkedHashSet<>();

    /** Number of Java type parameters, so the Python class can declare itself Generic. */
    public int typeParameterCount;

    /**
     * Fields Java initializes inline ({@code private IdListUpdateValue parentIds = new …}).
     * Maps field name -> Python class to construct, so {@code update.getParentIds().add(…)} works
     * rather than failing on {@code None}.
     */
    public final Map<String, String> defaults = new LinkedHashMap<>();

    public TypeModel(String javaName, String jsonType, String pythonName)
    {
        this.javaName = javaName;
        this.jsonType = jsonType;
        this.pythonName = pythonName;
    }
}
