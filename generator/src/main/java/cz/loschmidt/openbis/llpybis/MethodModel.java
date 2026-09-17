package cz.loschmidt.openbis.llpybis;

import java.util.ArrayList;
import java.util.List;

/** One reflected facade method of {@code IApplicationServerApi} / {@code IDataStoreServerApi}. */
public class MethodModel
{
    public final String name;

    public final List<String> paramNames = new ArrayList<>();

    public final List<String> paramTypes = new ArrayList<>();

    public String returnType;

    public MethodModel(String name)
    {
        this.name = name;
    }

    /**
     * Every V3 facade method takes the session token first; the client injects it, so it is not a
     * parameter of the generated Python method.
     */
    public boolean takesSessionToken()
    {
        return !paramTypes.isEmpty() && paramTypes.get(0).equals("java.lang.String")
                && paramNames.get(0).toLowerCase().contains("session");
    }
}
