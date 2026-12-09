package cz.loschmidt.openbis.llpybis;

import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.reflect.Parameter;
import java.net.URL;
import java.net.URLClassLoader;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.jar.JarEntry;
import java.util.jar.JarFile;

/** Reads the openBIS V3 DTOs and facade interfaces out of the compiled API jar. */
public class Reflector
{
    /** Marks a DTO and carries its wire discriminator; looked up by name to avoid a hard dependency. */
    private static final String JSON_OBJECT_ANNOTATION = "ch.systemsx.cisd.base.annotation.JsonObject";

    private final ClassLoader loader;

    private final List<String> classNames = new ArrayList<>();

    public Reflector(File apiJar, List<File> extraClasspath) throws Exception
    {
        List<URL> urls = new ArrayList<>();
        for (File f : extraClasspath)
        {
            urls.add(f.toURI().toURL());
        }
        urls.add(apiJar.toURI().toURL());
        // Parent is the platform loader, not the app loader: the jar is also on the app classpath,
        // and parent-first delegation would otherwise shadow the -parameters classes in `extra`.
        loader = new URLClassLoader(urls.toArray(new URL[0]), ClassLoader.getPlatformClassLoader());

        try (JarFile jar = new JarFile(apiJar))
        {
            for (Enumeration<JarEntry> e = jar.entries(); e.hasMoreElements(); )
            {
                String n = e.nextElement().getName();
                if (!n.endsWith(".class")
                        || !(n.contains("asapi/v3/dto") || n.contains("dssapi/v3/dto")))
                {
                    continue;
                }
                // Keep named nested classes (ListUpdateValue$ListUpdateActionAdd and friends are
                // needed for every metaData/relationship update); drop anonymous ones.
                if (n.matches(".*\\$\\d.*"))
                {
                    continue;
                }
                classNames.add(n.replace('/', '.').substring(0, n.length() - 6));
            }
        }
        Collections.sort(classNames);
    }

    public Class<?> load(String name)
    {
        try
        {
            return Class.forName(name, false, loader);
        } catch (Throwable t)
        {
            return null;
        }
    }

    /** All DTOs annotated with {@code @JsonObject}, keyed by Java class name. */
    public Map<String, TypeModel> reflectTypes() throws Exception
    {
        Class<?> jsonObject = load(JSON_OBJECT_ANNOTATION);
        if (jsonObject == null)
        {
            throw new IllegalStateException("@JsonObject not found on the classpath");
        }
        Method valueMethod = jsonObject.getMethod("value");

        Map<String, TypeModel> models = new LinkedHashMap<>();
        for (String name : classNames)
        {
            Class<?> c = load(name);
            if (c == null || c.isAnonymousClass())
            {
                continue;
            }
            Object ann = c.getAnnotation((Class) jsonObject);
            if (ann == null)
            {
                continue;
            }
            String jsonType = (String) valueMethod.invoke(ann);
            TypeModel m = new TypeModel(name, jsonType, Naming.pythonClassName(name));
            m.typeParameterCount = c.getTypeParameters().length;

            Class<?> sup = c.getSuperclass();
            if (sup != null && sup != Object.class && sup.getAnnotation((Class) jsonObject) != null)
            {
                m.superJavaName = sup.getName();
            }
            for (Class<?> iface : c.getInterfaces())
            {
                if (iface.getAnnotation((Class) jsonObject) != null)
                {
                    m.interfaceJavaNames.add(iface.getName());
                }
            }

            // Only declared fields: inherited ones come from the generated Python base class.
            for (Field f : c.getDeclaredFields())
            {
                if (Modifier.isStatic(f.getModifiers()) || f.isSynthetic())
                {
                    continue;
                }
                m.fields.put(f.getName(), f.getGenericType().getTypeName());
            }

            for (Method meth : c.getMethods())
            {
                String mn = meth.getName();
                if (!(mn.startsWith("with") || mn.startsWith("that")))
                {
                    continue;
                }
                if (meth.getDeclaringClass() != c)
                {
                    continue;
                }
                if (meth.getParameterCount() > 1)
                {
                    continue;
                }
                m.builders.put(mn, meth.getGenericReturnType().getTypeName());
                if (meth.getParameterCount() == 1)
                {
                    m.builderArgs.put(mn, meth.getGenericParameterTypes()[0].getTypeName());
                }
            }

            for (Method meth : c.getMethods())
            {
                // Any arity: FetchOptions has both a `count` field and count(int).
                if (m.fields.containsKey(meth.getName()))
                {
                    m.shadowedFields.add(meth.getName());
                }
            }

            if (c.isEnum())
            {
                for (Object constant : c.getEnumConstants())
                {
                    m.enumConstants.add(((Enum<?>) constant).name());
                }
            } else
            {
                collectDefaults(c, m);
            }
            collectStringConstants(c, m);
            models.put(name, m);
        }
        return models;
    }

    /**
     * {@code static final String} constants visible from the class, nearest declaration first,
     * so a delegation like {@code getOrCreateSorting(CODE)} can be ported with its value.
     */
    private static void collectStringConstants(Class<?> c, TypeModel m)
    {
        for (Class<?> k = c; k != null && k != Object.class; k = k.getSuperclass())
        {
            for (Field f : k.getDeclaredFields())
            {
                int mod = f.getModifiers();
                if (!Modifier.isStatic(mod) || !Modifier.isFinal(mod) || f.getType() != String.class
                        || m.stringConstants.containsKey(f.getName()))
                {
                    continue;
                }
                try
                {
                    f.setAccessible(true);
                    Object value = f.get(null);
                    if (value != null)
                    {
                        m.stringConstants.put(f.getName(), (String) value);
                    }
                } catch (Throwable t)
                {
                    // Unreadable constant: a delegation using it stays a stub.
                }
            }
        }
    }

    /**
     * Records which fields Java initializes inline, by instantiating the DTO and reading them
     * back. Only DTO-valued defaults matter: {@code parentIds = new IdListUpdateValue()} is what
     * makes {@code update.getParentIds().add(…)} work instead of failing on a null.
     */
    private void collectDefaults(Class<?> c, TypeModel m)
    {
        Object instance;
        Object second;
        try
        {
            java.lang.reflect.Constructor<?> ctor = c.getDeclaredConstructor();
            ctor.setAccessible(true);
            instance = ctor.newInstance();
            // A second instance exposes per-object defaults: OperationExecutionPermId seeds
            // itself with UUID.randomUUID(), which must not be baked in as a constant.
            second = ctor.newInstance();
        } catch (Throwable t)
        {
            return;
        }
        // Walk the whole chain: a constant like fieldType is *declared* on an abstract base but
        // *set* by the concrete subclass's constructor, so scanning declared fields alone
        // finds nothing on either.
        List<Field> fields = new ArrayList<>();
        for (Class<?> k = c; k != null && k != Object.class; k = k.getSuperclass())
        {
            fields.addAll(Arrays.asList(k.getDeclaredFields()));
        }
        for (Field f : fields)
        {
            if (Modifier.isStatic(f.getModifiers()) || f.isSynthetic())
            {
                continue;
            }
            try
            {
                f.setAccessible(true);
                Object value = f.get(instance);
                if (value == null)
                {
                    continue;
                }
                // Only a *constant* may be baked in. Two fresh DTOs are never equal(), so the
                // check applies to the value kinds that can be: enums, strings, booleans,
                // numbers and characters.
                Object other = f.get(second);
                boolean isConstantKind = value instanceof Enum<?> || value instanceof String
                        || value instanceof Boolean || value instanceof Number
                        || value instanceof Character;
                if (isConstantKind && other != null && !value.equals(other))
                {
                    // Differs per instance (OperationExecutionPermId seeds a random UUID).
                    continue;
                }
                String type = value.getClass().getName();
                if (value instanceof Enum<?>)
                {
                    // fieldType and friends: a constant the server needs, set by a
                    // package-private constructor and invisible to a field-type scan.
                    m.constantDefaults.put(f.getName(), "\"" + ((Enum<?>) value).name() + "\"");
                } else if (value instanceof String)
                {
                    m.constantDefaults.put(f.getName(),
                            "\"" + ((String) value).replace("\\", "\\\\").replace("\"", "\\\"") + "\"");
                } else if (value instanceof Boolean)
                {
                    m.constantDefaults.put(f.getName(), ((Boolean) value) ? "True" : "False");
                } else if (value instanceof Double || value instanceof Float)
                {
                    m.constantDefaults.put(f.getName(), pythonFloat(((Number) value).doubleValue()));
                } else if (value instanceof Number)
                {
                    m.constantDefaults.put(f.getName(), Long.toString(((Number) value).longValue()));
                } else if (value instanceof Character)
                {
                    char ch = (Character) value;
                    m.constantDefaults.put(f.getName(), ch == 0 ? "\"\\x00\""
                            : "\"" + String.valueOf(ch).replace("\\", "\\\\").replace("\"", "\\\"") + "\"");
                } else if (Naming.isDto(type))
                {
                    m.defaults.put(f.getName(), Naming.pythonClassName(type));
                }
            } catch (Throwable ignored)
            {
                // A field we cannot read simply has no recorded default.
            }
        }
    }

    /** A Java double as a Python float literal; infinities and NaN have no literal form. */
    private static String pythonFloat(double value)
    {
        if (Double.isNaN(value))
        {
            return "float(\"nan\")";
        }
        if (Double.isInfinite(value))
        {
            return value > 0 ? "float(\"inf\")" : "float(\"-inf\")";
        }
        return Double.toString(value);
    }

    /** Facade methods of an API interface, sorted for deterministic output. */
    public List<MethodModel> reflectFacade(String interfaceName)
    {
        Class<?> api = load(interfaceName);
        if (api == null)
        {
            throw new IllegalStateException("interface not found: " + interfaceName);
        }
        List<MethodModel> out = new ArrayList<>();
        for (Method m : api.getMethods())
        {
            MethodModel mm = new MethodModel(m.getName());
            for (Parameter p : m.getParameters())
            {
                mm.paramNames.add(p.getName());
                mm.paramTypes.add(p.getParameterizedType().getTypeName());
            }
            mm.returnType = m.getGenericReturnType().getTypeName();
            out.add(mm);
        }
        out.sort((a, b) ->
        {
            int c = a.name.compareTo(b.name);
            return c != 0 ? c : Integer.compare(a.paramTypes.size(), b.paramTypes.size());
        });
        return out;
    }
}
