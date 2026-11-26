/* Preact + htm, the Control Center's only runtime libraries (vendored, offline). Import from ui/index.js. */
import { h, render, Fragment, createContext, createPortal, createRef, cloneElement, toChildArray, Component, options }
    from "../vendor/preact.js";
import { useState, useEffect, useLayoutEffect, useMemo, useRef, useCallback, useContext, useReducer, useId }
    from "../vendor/hooks.js";
import htm from "../vendor/htm.js";

/** Tagged template for components: html`<${Card} title="Hi">...</${Card}>` */
export const html = htm.bind(h);

export {
    h, render, Fragment, createContext, createPortal, createRef, cloneElement, toChildArray, Component, options,
    useState, useEffect, useLayoutEffect, useMemo, useRef, useCallback, useContext, useReducer, useId,
};
